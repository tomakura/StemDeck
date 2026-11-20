"""Project + separation API (mounted under /api by server.create_app)."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import analysis, model_store, separation
from .events import EventBus
from .project import ProjectNotFound, ProjectStore
from .worker import Job, Worker

Separator = Callable[..., dict]  # same signature as separation.separate


class CreateFromPath(BaseModel):
    path: str
    model: str | None = Field(None, description="model id from /api/separation/models")
    stems: int = Field(4, description="4 or 6: picks the default model when model is omitted")


class Reseparate(BaseModel):
    model: str | None = Field(None, description="model id from /api/separation/models")
    stems: int = Field(4, description="4 or 6: picks the default model when model is omitted")


def build_router(store: ProjectStore, worker: Worker, bus: EventBus,
                 separator: Separator = separation.separate,
                 decoder: Callable[[Path], Any] = separation.decode,
                 analyzer: Callable[..., dict] = analysis.analyze,
                 ensure_model: Callable[..., None] | None = None) -> APIRouter:
    r = APIRouter(prefix="/api")

    def separate_with_download(job: Job, pid: str, audio, model_id: str) -> dict:
        """Fetch missing weights (progress reported with phase="download"), then separate."""
        if ensure_model is not None:
            try:
                ensure_model(model_id, on_progress=lambda f: job.progress(f, project=pid, phase="download"),
                             cancelled=job.cancel.is_set)
            except model_store.DownloadCancelled:
                raise separation.Cancelled()
        return separator(audio, model_id,
                         on_progress=lambda p: job.progress(p, project=pid, phase="separate"),
                         cancelled=job.cancel.is_set)

    def not_found(e: Exception):
        return HTTPException(404, f"not found: {e}")

    def pick_model(model: str | None, stems: int) -> str:
        try:
            return separation.resolve_model(model if model else stems)
        except ValueError as e:
            raise HTTPException(422, str(e))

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

    def start(source: Path, model_id: str) -> dict:
        stem_count = len(separation.MODELS[model_id]["stems"])
        project = store.create(source, stem_count, model_id)
        pid = project["id"]
        bus.publish({"type": "project", "id": pid, "status": "separating"})

        def run(job: Job):
            try:
                audio = decoder(store.dir(pid) / project["source"])
                stems = separate_with_download(job, pid, audio, model_id)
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
        model_id = pick_model(body.model, body.stems)
        path = Path(body.path)
        if not path.is_file():
            raise HTTPException(422, "file not found")
        return start(path, model_id)

    @r.post("/projects/upload")
    async def create_from_upload(request: Request, filename: str, stems: int = 4, model: str | None = None):
        """Raw request body = the audio file (browser dev mode, no native dialog)."""
        model_id = pick_model(model, stems)
        suffix = Path(filename).suffix.lower()[:8] or ".bin"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{Path(filename).stem[:80] or 'upload'}{suffix}"
            with path.open("wb") as f:
                async for chunk in request.stream():
                    f.write(chunk)
            if path.stat().st_size == 0:
                raise HTTPException(422, "empty upload")
            return start(path, model_id)

    @r.post("/projects/{pid}/separate")
    def reseparate(pid: str, body: Reseparate):
        """Separate the project's source again with another model / stem count.
        The current stems stay playable until the new ones are swapped in."""
        try:
            p = store.get(pid)
        except ProjectNotFound as e:
            raise not_found(e)
        if p["status"] != "ready":
            raise HTTPException(409, "stems are not ready")
        if p.get("reseparating"):
            raise HTTPException(409, "already re-separating")
        model_id = pick_model(body.model, body.stems)

        def run(job: Job):
            try:
                audio = decoder(store.dir(pid) / p["source"])
                stems = separate_with_download(job, pid, audio, model_id)
                store.replace_stems(pid, stems, separation.SAMPLE_RATE, model_id)
                bus.publish({"type": "project", "id": pid, "status": "ready", "reseparated": True})
                submit_analysis(pid, stems, separation.SAMPLE_RATE)
                return {"project": pid}
            except separation.Cancelled:
                store.set_reseparating(pid, None)
                bus.publish({"type": "project", "id": pid, "status": "ready", "reseparated": False})
                return None
            except Exception as e:
                store.set_reseparating(pid, None)
                bus.publish({"type": "project", "id": pid, "status": "ready", "reseparated": False, "error": str(e)})
                raise

        # mark first: a fast job may finish (and clear the mark) before submit returns
        store.set_reseparating(pid, {"model": model_id})
        job = worker.submit("separate", run)
        store.set_reseparating(pid, {"model": model_id, "job": job.id}, only_if_set=True)
        return {"project": store.get(pid), "job": job.id}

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

    @r.get("/separation/models")
    def models():
        """{model id: {label, stems, size_mb, note}}. Pass the id as `model` when creating a project."""
        return separation.public_models()

    return r
