"""HQ playback API (mounted under /api by server.create_app)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .hq import HQService
from .project import ProjectNotFound


class HQRequest(BaseModel):
    version: int
    tempo: float
    semis: dict[str, float]  # {stem: semitones} for every stem (0 = not pitched)
    position: float = 0.0    # seconds on the source timeline: render nearest chunks first


def build_hq_router(hq: HQService) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.post("/projects/{pid}/hq")
    def request_hq(pid: str, body: HQRequest):
        try:
            return {"job": hq.request(pid, body.version, body.tempo, body.semis, body.position)}
        except ProjectNotFound as e:
            raise HTTPException(404, f"not found: {e}")
        except ValueError as e:
            raise HTTPException(422, str(e))

    @r.delete("/projects/{pid}/hq")
    def cancel_hq(pid: str):
        hq.cancel(pid)
        return {"ok": True}

    @r.get("/projects/{pid}/hq/{key}/{index}")
    def get_chunk(pid: str, key: str, index: int):
        try:
            path = hq.cache_dir(pid, key) / f"chunk_{index:04d}.flac"
        except (ProjectNotFound, ValueError) as e:
            raise HTTPException(404, f"not found: {e}")
        if not path.is_file():
            raise HTTPException(404, "chunk not rendered")
        return FileResponse(path, media_type="audio/flac")

    return r
