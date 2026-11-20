"""Settings API (mounted under /api by server.create_app)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .settings import DEFAULTS, SettingsStore


def build_settings_router(settings: SettingsStore) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.get("/settings")
    def get_settings():
        return {"settings": settings.get(), "defaults": DEFAULTS}

    @r.patch("/settings")
    def update_settings(patch: dict[str, Any]):
        try:
            return {"settings": settings.update(patch), "defaults": DEFAULTS}
        except ValueError as e:
            raise HTTPException(422, str(e))

    return r
