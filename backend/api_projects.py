"""Project + separation API (mounted under /api by server.create_app)."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import analysis, export, separation
from .events import EventBus
from .project import ProjectNotFound, ProjectStore
from .worker import Job, Worker

Separator = Callable[..., dict]  # same signature as separation.separate


class CreateFromPath(BaseModel):
    path: str
    stems: int = Field(4, description="4 or 6")


class ExportRequest(BaseModel):
    path: str


def build_router(store: ProjectStore, worker: Worker, bus: EventBus,
                 separator: Separator = separation.separate,
                 decoder: Callable[[Path], Any] = separation.decode,
                 analyzer: Callable[..., dict] = analysis.analyze) -> APIRouter:
    r = APIRouter(prefix="/api")

    def not_found(e: Exception):
        return HTTPException(404, f"not found: {e}")

    def check_stems(n: int) -> None:
        if n not in separation.MODELS:
            raise HTTPException(422, f"stems must be one of {sorted(separation.MODELS)}")

    def submit_analysis(pid: str, stems: dict | None = None, sr: int | None = None):
        """Queue tempo/beat/key analysis. Uses in-memory stems right after
        separation; otherwise reloads them from the FLAC files."""
        store.set_analysis(pid, "queued")
        bus.publish({"type": "analysis", "id": pid, "status": "queued"})

        def run(job: Job):
            try:
                store.set_analysis(pid, "running")
                bus.publish({"type": "analysis", "id": pid, "status": "running"})
                s, rate = (stems, sr) if stems is not None else store.load_stems(pid)
                result = analyzer(s, rate)
                store.set_analysis(pid, "ready", result=result)
                bus.publish({"type": "analysis", "id": pid, "status": "ready"})
                return {"project": pid}
            except Exception as e:
                store.set_analysis(pid, "error", error=str(e))
                bus.publish({"type": "analysis", "id": pid, "status": "error", "error": str(e)})
                raise

        return worker.submit("analyze", run)

    def analysis_view(p: dict) -> dict:
        auto, overrides = p.get("analysis"), p.get("analysis_overrides") or {}
        return {"status": p.get("analysis_status"), "error": p.get("analysis_error"),
                "auto": auto, "overrides": overrides, "effective": analysis.effective(auto, overrides)}

    def start(source: Path, stem_count: int) -> dict:
        project = store.create(source, stem_count, separation.MODELS[stem_count])
        pid = project["id"]
        bus.publish({"type": "project", "id": pid, "status": "separating"})

        def run(job: Job):
            try:
                audio = decoder(store.dir(pid) / project["source"])
                stems = separator(audio, stem_count,
                                  on_progress=lambda p: job.progress(p, project=pid),
                                  cancelled=job.cancel.is_set)
                store.save_stems(pid, stems, separation.SAMPLE_RATE)
                bus.publish({"type": "project", "id": pid, "status": "ready"})
                submit_analysis(pid, stems, separation.SAMPLE_RATE)
                return {"project": pid}
            except separation.Cancelled:
                store.set_status(pid, "cancelled")
                bus.publish({"type": "project", "id": pid, "status": "cancelled"})
                return None
            except Exception as e:
                store.set_status(pid, "error", str(e))
                bus.publish({"type": "project", "id": pid, "status": "error", "error": str(e)})
                raise

        job = worker.submit("separate", run)
        return {"project": store.get(pid), "job": job.id}

    @r.post("/projects")
    def create_from_path(body: CreateFromPath):
        """Path comes from the native file dialog (pywebview)."""
        check_stems(body.stems)
        path = Path(body.path)
        if not path.is_file():
            raise HTTPException(422, "file not found")
        return start(path, body.stems)

    @r.post("/projects/upload")
    async def create_from_upload(request: Request, filename: str, stems: int = 4):
        """Raw request body = the audio file (browser dev mode, no native dialog)."""
        check_stems(stems)
        suffix = Path(filename).suffix.lower()[:8] or ".bin"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{Path(filename).stem[:80] or 'upload'}{suffix}"
            with path.open("wb") as f:
                async for chunk in request.stream():
                    f.write(chunk)
            if path.stat().st_size == 0:
                raise HTTPException(422, "empty upload")
            return start(path, stems)

    @r.get("/projects")
    def list_projects():
        return store.list()

    @r.get("/projects/{pid}")
    def get_project(pid: str):
        try:
            return store.get(pid)
        except ProjectNotFound as e:
            raise not_found(e)

    @r.patch("/projects/{pid}")
    def update_project(pid: str, patch: dict[str, Any]):
        try:
            return store.update(pid, patch)
        except ProjectNotFound as e:
            raise not_found(e)
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            raise HTTPException(422, str(e))

    @r.delete("/projects/{pid}")
    def delete_project(pid: str):
        try:
            store.delete(pid)
        except ProjectNotFound as e:
            raise not_found(e)
        return {"ok": True}

    @r.get("/projects/{pid}/stems/{name}")
    def get_stem(pid: str, name: str):
        try:
            return FileResponse(store.stem_path(pid, name), media_type="audio/flac")
        except ProjectNotFound as e:
            raise not_found(e)

    @r.get("/projects/{pid}/peaks")
    def get_peaks(pid: str):
        try:
            return FileResponse(store.peaks_path(pid), media_type="application/json")
        except ProjectNotFound as e:
            raise not_found(e)

    @r.get("/projects/{pid}/analysis")
    def get_analysis(pid: str):
        try:
            return analysis_view(store.get(pid))
        except ProjectNotFound as e:
            raise not_found(e)

    @r.patch("/projects/{pid}/analysis/overrides")
    def update_overrides(pid: str, patch: dict[str, Any]):
        """User corrections: bpm (x2 / /2 / tapped), downbeat_offset, global_key,
        key_segments. null clears a field back to the automatic value."""
        try:
            p = store.get(pid)
            clean = analysis.validate_overrides(patch, p.get("analysis"))
            return analysis_view(store.update_analysis_overrides(pid, clean))
        except ProjectNotFound as e:
            raise not_found(e)
        except (ValueError, TypeError, KeyError) as e:
            raise HTTPException(422, str(e))

    @r.post("/projects/{pid}/analysis")
    def reanalyze(pid: str):
        try:
            p = store.get(pid)
        except ProjectNotFound as e:
            raise not_found(e)
        if p["status"] != "ready":
            raise HTTPException(409, "stems are not ready")
        return {"job": submit_analysis(pid).id}

    @r.post("/projects/{pid}/export")
    def export_mix(pid: str, body: ExportRequest):
        """Render the current mix to a WAV file. Path comes from the native save dialog."""
        try:
            p = store.get(pid)
        except ProjectNotFound as e:
            raise not_found(e)
        if p["status"] != "ready":
            raise HTTPException(409, "stems are not ready")
        try:
            target = export.validate_target(body.path)
        except ValueError as e:
            raise HTTPException(422, str(e))

        def run(job: Job):
            stems, sr = store.load_stems(pid)
            job.progress(0.02)
            audio = export.mixdown(stems, sr, store.get(pid),
                                   on_progress=lambda f: job.progress(0.02 + 0.93 * f),
                                   cancelled=job.cancel.is_set)
            if audio is None:
                return None
            peak_db = export.write_wav(target, audio, sr)
            return {"path": str(target), "peak_db": round(peak_db, 2), "seconds": audio.shape[1] / sr}

        return {"job": worker.submit("export", run).id}

    @r.get("/separation/models")
    def models():
        return {str(k): v for k, v in separation.MODELS.items()}

    return r
