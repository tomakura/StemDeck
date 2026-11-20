"""FastAPI app: local-only API guarded by a per-launch token, Host and Origin checks."""
from __future__ import annotations

import asyncio
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import analysis, model_store
from .api_export import build_export_router
from .api_hq import build_hq_router
from .api_models import build_models_router
from .hq import HQService
from .api_projects import build_router
from .api_settings import build_settings_router
from .events import EventBus
from .project import ProjectStore
from .settings import SettingsStore
from .worker import Job, Worker

TOKEN_HEADER = "x-stemdeck-token"


def create_app(*, token: str, port: int, dist_dir: Path | None, data_dir: Path,
               extra_origins: tuple[str, ...] = (), separator=None, decoder=None,
               analyzer=None) -> FastAPI:
    app = FastAPI(title="StemDeck", docs_url=None, redoc_url=None, openapi_url=None)
    bus = EventBus()
    worker = Worker(bus)
    store = ProjectStore(data_dir)
    app.state.bus = bus
    app.state.worker = worker
    app.state.store = store
    settings = SettingsStore(data_dir)
    app.state.settings = settings
    if analyzer is None:
        def analyzer(stems, sr):  # modulation sensitivity comes from the settings
            return analysis.analyze(stems, sr, key_sensitivity=settings.get()["key_sensitivity"])
    overrides = {k: v for k, v in (("separator", separator), ("decoder", decoder),
                                   ("analyzer", analyzer)) if v is not None}
    # Real separation downloads missing weights first (with progress); a test
    # double for the separator needs no weights.
    ensure_model = model_store.ensure if separator is None else None
    app.include_router(build_router(store, worker, bus, ensure_model=ensure_model, **overrides))
    app.include_router(build_settings_router(settings))
    app.include_router(build_export_router(store, worker, settings))
    hq = HQService(store, bus)
    app.state.hq = hq
    app.include_router(build_hq_router(hq))
    models_router, downloads = build_models_router(bus)
    app.state.downloads = downloads
    app.include_router(models_router)

    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}", *extra_origins}

    def token_ok(value: str | None) -> bool:
        return value is not None and secrets.compare_digest(value, token)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # DNS-rebinding guard: only our own host names.
        if request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"detail": "bad host"}, status_code=403)
        if request.url.path.startswith("/api/"):
            supplied = request.headers.get(TOKEN_HEADER) or request.query_params.get("token")
            if not token_ok(supplied):
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    if extra_origins:
        # --dev: the UI is served by Vite on another origin. Added after the
        # guard so it sits outside it and answers preflights (which carry no
        # token); actual requests still pass the token check.
        from fastapi.middleware.cors import CORSMiddleware
        app.add_middleware(CORSMiddleware, allow_origins=list(extra_origins),
                           allow_methods=["*"], allow_headers=[TOKEN_HEADER, "content-type"])

    @app.get("/api/ping")
    def ping():
        return {"ok": True, "time": time.time()}

    @app.post("/api/debug/demo-job")
    def demo_job(seconds: float = 2.0):
        """Fake job used to exercise the worker + WebSocket progress path."""
        def run(job: Job):
            steps = 20
            for i in range(steps):
                if job.cancel.is_set():
                    return None
                time.sleep(seconds / steps)
                job.progress((i + 1) / steps)
            return {"slept": seconds}
        return {"id": worker.submit("demo", run).id}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: int):
        return {"ok": worker.cancel(job_id)}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if origin not in allowed_origins or not token_ok(websocket.query_params.get("token")):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        sub = bus.subscribe()
        _, q = sub
        try:
            while True:
                event = await q.get()
                await websocket.send_json(event)
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            bus.unsubscribe(sub)

    if dist_dir is not None and dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="static")

    return app
