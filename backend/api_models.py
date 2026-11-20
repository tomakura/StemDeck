"""Model manager API (mounted under /api by server.create_app)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from . import model_store, separation
from .events import EventBus
from .worker import Job, Worker


def build_models_router(bus: EventBus) -> tuple[APIRouter, Worker]:
    r = APIRouter(prefix="/api")
    worker = Worker(bus, name="stemdeck-downloads")
    active: dict[str, int] = {}  # model id -> download job id

    def check(model_id: str) -> str:
        if model_id not in separation.MODELS:
            raise HTTPException(404, f"unknown model {model_id!r}")
        return model_id

    @r.get("/models/status")
    def models_status():
        """{model id: {downloaded, bytes, downloading: job id | null}}"""
        return {mid: {**s, "downloading": active.get(mid)} for mid, s in model_store.all_status().items()}

    @r.post("/models/{model_id}/download")
    def download(model_id: str):
        check(model_id)
        if model_id in active:
            return {"job": active[model_id]}

        def run(job: Job):
            try:
                model_store.ensure(model_id, on_progress=lambda f: job.progress(f, model=model_id),
                                   cancelled=job.cancel.is_set)
                return {"model": model_id, **model_store.status(model_id)}
            except model_store.DownloadCancelled:
                return None
            finally:
                active.pop(model_id, None)

        job = worker.submit("download", run)
        active[model_id] = job.id
        return {"job": job.id}

    @r.delete("/models/{model_id}")
    def delete(model_id: str):
        check(model_id)
        if model_id in active:
            raise HTTPException(409, "download in progress")
        return {"freed": model_store.delete(model_id), **model_store.status(model_id)}

    return r, worker
