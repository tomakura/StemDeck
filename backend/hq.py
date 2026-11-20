"""Background high-quality rendering for playback.

When the key or tempo changes, the UI asks for HQ audio of every stem that is
actually processed (semitones != 0 or tempo != 1). Chunks are rendered with
Rubber Band R2 (render.render_chunk: padded context, baked equal-power
crossfades, constant offset removed) nearest the playhead first, round-robin
across stems so all stems of a chunk become ready together, and announced as
`hq` events. A new request for the same project cancels the old job between
chunks. Runs on its own worker so it never delays separation or export.

Chunks are stored as 24-bit FLAC scaled by HEADROOM (stretched audio can
peak above full scale); the player multiplies by 1 / HEADROOM.
"""
from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

import numpy as np
import soundfile as sf

from . import render
from .events import EventBus
from .project import ProjectStore
from .worker import Job, Worker

HEADROOM = 0.5
KEEP_CACHE_DIRS = 12  # per project (≈ 3 key/tempo settings × 4 stems)
SETTINGS = render.RenderSettings()


def _write_chunk(path: Path, data: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp.flac")
    sf.write(tmp, np.clip(data * HEADROOM, -1.0, 1.0).T, sr, subtype="PCM_24", format="FLAC")
    os.replace(tmp, path)


class HQService:
    def __init__(self, store: ProjectStore, bus: EventBus) -> None:
        self.store = store
        self.bus = bus
        self.worker = Worker(bus, name="stemdeck-hq")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._stems: tuple[str, dict[str, np.ndarray], int] | None = None  # one project cached

    def stop(self) -> None:
        self.worker.stop()

    def cache_dir(self, pid: str, key: str) -> Path:
        if not key.isalnum():
            raise ValueError("bad cache key")
        return self.store.dir(pid) / "hq" / key

    def _load(self, pid: str) -> tuple[dict[str, np.ndarray], int]:
        if self._stems is None or self._stems[0] != pid:
            stems, sr = self.store.load_stems(pid)
            self._stems = (pid, stems, sr)
        return self._stems[1], self._stems[2]

    def request(self, pid: str, version: int, tempo: float, semis: dict[str, float], position: float) -> int:
        """Start rendering; returns the job id. semis: {stem: semitones} for every stem."""
        p = self.store.get(pid)
        unknown = set(semis) - set(p["stems"])
        if unknown:
            raise ValueError(f"unknown stems: {sorted(unknown)}")
        if not 0.5 <= tempo <= 1.5:
            raise ValueError("tempo must be within 0.5..1.5")
        work = {name: float(s) for name, s in semis.items() if s != 0 or tempo != 1.0}
        source_version = str(p.get("source_version", 1))

        with self._lock:
            old = self._jobs.get(pid)
            if old is not None:
                old.cancel.set()

            def run(job: Job):
                if not work:
                    return {"version": version, "chunks": 0}
                stems, sr = self._load(pid)
                n_src = max(a.shape[1] for a in stems.values())
                plans = render.plan_chunks(n_src, sr, tempo, SETTINGS)
                keys = {name: render.cache_key(pid, name, source_version, s, tempo, SETTINGS) for name, s in work.items()}
                self._prune(pid, keep=set(keys.values()))
                order = render.order_from(plans, int(position * sr))
                total, done = len(order) * len(work), 0
                for plan in order:
                    for name, s in work.items():
                        if job.cancel.is_set():
                            return None
                        path = self.cache_dir(pid, keys[name]) / f"chunk_{plan.index:04d}.flac"
                        if not path.exists():
                            data = render.render_chunk(stems[name], sr, plan, s, tempo, SETTINGS,
                                                       first=plan.index == 0, last=plan.index == len(plans) - 1)
                            _write_chunk(path, data, sr)
                        done += 1
                        self.bus.publish({
                            "type": "hq", "project": pid, "version": version, "stem": name,
                            "index": plan.index, "src_start": plan.src_start, "src_end": plan.src_end,
                            "out_start": plan.out_start, "out_len": plan.out_len,
                            "url": f"/api/projects/{pid}/hq/{keys[name]}/{plan.index}",
                            "progress": done / total,
                        })
                return {"version": version, "chunks": done}

            job = self.worker.submit("hq", run)
            self._jobs[pid] = job
            return job.id

    def cancel(self, pid: str) -> None:
        with self._lock:
            job = self._jobs.pop(pid, None)
        if job is not None:
            job.cancel.set()

    def _prune(self, pid: str, keep: set[str]) -> None:
        root = self.store.dir(pid) / "hq"
        if not root.is_dir():
            return
        dirs = sorted((d for d in root.iterdir() if d.is_dir() and d.name not in keep),
                      key=lambda d: d.stat().st_mtime, reverse=True)
        for d in dirs[max(0, KEEP_CACHE_DIRS - len(keep)):]:
            shutil.rmtree(d, ignore_errors=True)
