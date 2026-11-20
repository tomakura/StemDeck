"""App-wide settings persisted in data/settings.json."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from .analysis import KEY_SENSITIVITY

DEFAULTS: dict[str, Any] = {
    "default_model": None,        # separation model id; None = the first one the API lists
    "key_sensitivity": "normal",  # off / low / normal (modulation detection)
    "export_bit_depth": 24,       # 16 or 24 (WAV PCM)
    "export_normalize": True,     # scale the mix down if it would clip (peak -> -1 dBFS)
    "realtime_quality": "standard",  # standard / high (Signalsmith block size)
    "hq_playback": True,          # render R2 chunks in the background and switch to them
}


def _validate(key: str, value: Any) -> Any:
    if key == "default_model":
        if value is not None and not isinstance(value, str):
            raise ValueError("default_model must be a model id or null")
        return value
    if key == "key_sensitivity":
        if value not in KEY_SENSITIVITY:
            raise ValueError(f"key_sensitivity must be one of {sorted(KEY_SENSITIVITY)}")
        return value
    if key == "export_bit_depth":
        if value not in (16, 24):
            raise ValueError("export_bit_depth must be 16 or 24")
        return value
    if key in ("export_normalize", "hq_playback"):
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value
    if key == "realtime_quality":
        if value not in ("standard", "high"):
            raise ValueError("realtime_quality must be standard or high")
        return value
    raise ValueError(f"unknown setting: {key}")


class SettingsStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / "settings.json"
        self._lock = threading.Lock()

    def get(self) -> dict[str, Any]:
        stored: dict[str, Any] = {}
        if self.path.is_file():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                stored = {}
        out = dict(DEFAULTS)
        for k, v in stored.items():
            if k in DEFAULTS:
                try:
                    out[k] = _validate(k, v)
                except ValueError:
                    pass  # ignore a bad stored value, keep the default
        return out

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        clean = {k: _validate(k, v) for k, v in patch.items()}
        with self._lock:
            current = self.get()
            current.update(clean)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".settings.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(current, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            return current
