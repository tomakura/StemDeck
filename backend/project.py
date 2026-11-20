"""Project storage: data/projects/<id>/{source.*, stems/*.flac, peaks.json, project.json}.

Positions (loop points) are stored in source samples at the stems' sample rate.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

SAMPLES_PER_PEAK = 441  # 100 peaks per second at 44.1 kHz

# Stems that do not follow key changes by default (still follow tempo).
UNPITCHED_BY_DEFAULT = {"drums"}


class ProjectNotFound(KeyError):
    pass


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def default_mixer(stem_names: list[str]) -> dict:
    return {
        "stems": {name: {"gain_db": 0.0, "mute": False, "solo": False,
                         "key_follow": name not in UNPITCHED_BY_DEFAULT}
                  for name in stem_names},
        "master_db": 0.0,
    }


def compute_peaks(audio: np.ndarray, samples_per_peak: int = SAMPLES_PER_PEAK) -> list[float]:
    """(channels, n) -> flat [min0, max0, min1, max1, ...] over the channel mix, 3 decimals."""
    mono = audio.mean(axis=0)
    n = int(np.ceil(len(mono) / samples_per_peak))
    padded = np.pad(mono, (0, n * samples_per_peak - len(mono)))
    frames = padded.reshape(n, samples_per_peak)
    out = np.empty(2 * n, dtype=np.float32)
    out[0::2] = frames.min(axis=1)
    out[1::2] = frames.max(axis=1)
    return np.round(out, 3).tolist()


class ProjectStore:
    # Fields a client may change with PATCH; everything else is managed here.
    EDITABLE = {"name", "mixer", "key", "tempo", "loop"}

    def __init__(self, root: Path) -> None:
        self.root = Path(root) / "projects"
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def dir(self, pid: str) -> Path:
        if not pid.isalnum():  # ids are hex; also blocks path traversal
            raise ProjectNotFound(pid)
        return self.root / pid

    # ---------------------------------------------------------------- create / read
    def create(self, source: Path, stem_count: int, model: str) -> dict:
        source = Path(source)
        pid = uuid.uuid4().hex[:12]
        d = self.dir(pid)
        (d / "stems").mkdir(parents=True)
        dest = d / f"source{source.suffix.lower()}"
        shutil.copyfile(source, dest)
        now = time.time()
        project = {
            "id": pid, "name": source.stem, "created": now, "updated": now,
            "source": dest.name, "source_version": 1,
            "stem_count": stem_count, "model": model,
            "status": "separating", "error": None,
            "sample_rate": None, "length": None, "stems": [],
            "mixer": default_mixer([]), "key": 0, "tempo": 1.0,
            "loop": {"enabled": False, "start": 0, "end": 0},
            # automatic analysis (backend/analysis.py) and the user's corrections, kept apart
            "analysis_status": "pending", "analysis_error": None,
            "analysis": None, "analysis_overrides": {},
        }
        _write_json_atomic(d / "project.json", project)
        return project

    def get(self, pid: str) -> dict:
        path = self.dir(pid) / "project.json"
        if not path.is_file():
            raise ProjectNotFound(pid)
        return json.loads(path.read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        items = []
        for d in self.root.iterdir():
            f = d / "project.json"
            if f.is_file():
                p = json.loads(f.read_text(encoding="utf-8"))
                items.append({k: p.get(k) for k in
                              ("id", "name", "created", "updated", "status", "stem_count", "length", "sample_rate")})
        return sorted(items, key=lambda p: p["updated"] or 0, reverse=True)

    # ---------------------------------------------------------------- update
    def _save(self, project: dict) -> dict:
        project["updated"] = time.time()
        _write_json_atomic(self.dir(project["id"]) / "project.json", project)
        return project

    def set_status(self, pid: str, status: str, error: str | None = None) -> dict:
        with self._lock:
            p = self.get(pid)
            p["status"], p["error"] = status, error
            return self._save(p)

    def update(self, pid: str, patch: dict[str, Any]) -> dict:
        unknown = set(patch) - self.EDITABLE
        if unknown:
            raise ValueError(f"not editable: {sorted(unknown)}")
        with self._lock:
            p = self.get(pid)
            for key, value in patch.items():
                if key == "mixer":
                    stems = value.get("stems", {})
                    bad = set(stems) - set(p["mixer"]["stems"])
                    if bad:
                        raise ValueError(f"unknown stems: {sorted(bad)}")
                    for name, settings in stems.items():
                        p["mixer"]["stems"][name].update(settings)
                    if "master_db" in value:
                        p["mixer"]["master_db"] = float(value["master_db"])
                elif key == "loop":
                    p["loop"].update(value)
                elif key == "key":
                    p["key"] = int(value)
                    if not -12 <= p["key"] <= 12:
                        raise ValueError("key must be within -12..12")
                elif key == "tempo":
                    p["tempo"] = float(value)
                    if not 0.5 <= p["tempo"] <= 1.5:
                        raise ValueError("tempo must be within 0.5..1.5")
                else:
                    p[key] = value
            return self._save(p)

    def save_stems(self, pid: str, stems: dict[str, np.ndarray], sample_rate: int) -> dict:
        """Write stems (channels, n) as 24-bit FLAC plus peaks, then mark ready."""
        d = self.dir(pid)
        peaks = {}
        length = None
        for name, audio in stems.items():
            sf.write(d / "stems" / f"{name}.flac", np.clip(audio, -1, 1).T, sample_rate, subtype="PCM_24")
            peaks[name] = compute_peaks(audio)
            length = audio.shape[1]
        _write_json_atomic(d / "peaks.json", {"samples_per_peak": SAMPLES_PER_PEAK,
                                              "sample_rate": sample_rate, "stems": peaks})
        with self._lock:
            p = self.get(pid)
            p.update(stems=list(stems), sample_rate=sample_rate, length=length,
                     mixer=default_mixer(list(stems)), status="ready", error=None)
            p["loop"] = {"enabled": False, "start": 0, "end": length}
            return self._save(p)

    def replace_stems(self, pid: str, stems: dict[str, np.ndarray], sample_rate: int, model: str) -> dict:
        """Re-separation result: swap in new stems while keeping the user's work.

        Key, tempo, loop and analysis corrections stay; mixer settings carry
        over for stems with the same name (new stems get defaults). The new
        files are written next to the old ones and swapped in at the end, so a
        failure midway leaves the project as it was. source_version is bumped
        so HQ caches of the old stems are not reused."""
        d = self.dir(pid)
        new_dir, old_dir = d / "stems.new", d / "stems.old"
        shutil.rmtree(new_dir, ignore_errors=True)
        new_dir.mkdir()
        peaks, length = {}, None
        for name, audio in stems.items():
            sf.write(new_dir / f"{name}.flac", np.clip(audio, -1, 1).T, sample_rate, subtype="PCM_24")
            peaks[name] = compute_peaks(audio)
            length = audio.shape[1]
        with self._lock:
            p = self.get(pid)
            shutil.rmtree(old_dir, ignore_errors=True)
            os.replace(d / "stems", old_dir)
            os.replace(new_dir, d / "stems")
            _write_json_atomic(d / "peaks.json", {"samples_per_peak": SAMPLES_PER_PEAK,
                                                  "sample_rate": sample_rate, "stems": peaks})
            mixer = default_mixer(list(stems))
            for name, settings in p["mixer"]["stems"].items():
                if name in mixer["stems"]:
                    mixer["stems"][name].update(settings)
            mixer["master_db"] = p["mixer"].get("master_db", 0.0)
            p.update(stems=list(stems), sample_rate=sample_rate, length=length, mixer=mixer,
                     model=model, stem_count=len(stems), status="ready", error=None,
                     source_version=int(p.get("source_version", 1)) + 1, reseparating=None)
            p["loop"]["end"] = min(p["loop"].get("end", length), length)
            saved = self._save(p)
        shutil.rmtree(old_dir, ignore_errors=True)
        return saved

    def set_reseparating(self, pid: str, value: dict | None, *, only_if_set: bool = False) -> dict:
        with self._lock:
            p = self.get(pid)
            if only_if_set and not p.get("reseparating"):
                return p
            p["reseparating"] = value
            return self._save(p)

    def load_stems(self, pid: str) -> tuple[dict[str, np.ndarray], int]:
        p = self.get(pid)
        stems, sr = {}, p["sample_rate"]
        for name in p["stems"]:
            data, sr = sf.read(self.dir(pid) / "stems" / f"{name}.flac", dtype="float32", always_2d=True)
            stems[name] = data.T
        return stems, sr

    def set_analysis(self, pid: str, status: str, result: dict | None = None,
                     error: str | None = None) -> dict:
        with self._lock:
            p = self.get(pid)
            p["analysis_status"], p["analysis_error"] = status, error
            if result is not None:
                p["analysis"] = result
            return self._save(p)

    def update_analysis_overrides(self, pid: str, patch: dict) -> dict:
        """patch is already validated; a None value removes that override."""
        with self._lock:
            p = self.get(pid)
            o = dict(p.get("analysis_overrides") or {})
            for k, v in patch.items():
                if v is None:
                    o.pop(k, None)
                else:
                    o[k] = v
            p["analysis_overrides"] = o
            return self._save(p)

    def stem_path(self, pid: str, name: str) -> Path:
        p = self.get(pid)
        if name not in p["stems"]:
            raise ProjectNotFound(f"{pid}/{name}")
        return self.dir(pid) / "stems" / f"{name}.flac"

    def peaks_path(self, pid: str) -> Path:
        path = self.dir(pid) / "peaks.json"
        if not path.is_file():
            raise ProjectNotFound(pid)
        return path

    def delete(self, pid: str) -> None:
        d = self.dir(pid)
        if not (d / "project.json").is_file():
            raise ProjectNotFound(pid)
        shutil.rmtree(d)
