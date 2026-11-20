"""Export API (mounted under /api by server.create_app)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import export
from .project import ProjectNotFound, ProjectStore
from .settings import SettingsStore
from .worker import Job, Worker


class ExportRequest(BaseModel):
    path: str


def build_export_router(store: ProjectStore, worker: Worker, settings: SettingsStore) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.post("/projects/{pid}/export")
    def export_mix(pid: str, body: ExportRequest):
        """Render the current mix to a WAV file. Path comes from the native save dialog."""
        try:
            p = store.get(pid)
        except ProjectNotFound as e:
            raise HTTPException(404, f"not found: {e}")
        if p["status"] != "ready":
            raise HTTPException(409, "stems are not ready")
        try:
            target = export.validate_target(body.path)
        except ValueError as e:
            raise HTTPException(422, str(e))
        opts = settings.get()

        def run(job: Job):
            stems, sr = store.load_stems(pid)
            job.progress(0.02)
            audio = export.mixdown(stems, sr, store.get(pid),
                                   on_progress=lambda f: job.progress(0.02 + 0.93 * f),
                                   cancelled=job.cancel.is_set)
            if audio is None:
                return None
            original_peak = export.peak_db(audio)
            gain_db = 0.0
            if opts["export_normalize"]:
                audio, gain_db = export.prevent_clipping(audio)
            peak = export.write_wav(target, audio, sr, bit_depth=opts["export_bit_depth"])
            return {"path": str(target), "peak_db": round(peak, 2), "original_peak_db": round(original_peak, 2),
                    "gain_db": round(gain_db, 2), "seconds": audio.shape[1] / sr}

        return {"job": worker.submit("export", run).id}

    return r
