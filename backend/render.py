"""High-quality pitch/tempo rendering with Rubber Band (via pedalboard).

Chunked rendering lets playback switch to HQ audio before the whole song is
done. All positions are in *source* samples; output position = source / tempo.

Chunk i covers source [i*L, (i+1)*L). It is rendered with `pad` extra source
samples on both sides (so the stretcher has context), then trimmed to the
output range [O_i, O_{i+1} + X) where O_i = round(i*L / tempo) and X is the
crossfade length. The X-sample tail overlaps the next chunk's head; fades are
baked in (equal-power), so playback just sums chunks scheduled at O_i.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
import soundfile as sf
from pedalboard import time_stretch


@dataclass(frozen=True)
class RenderSettings:
    chunk_seconds: float = 8.0
    pad_seconds: float = 0.5
    xfade_seconds: float = 0.03
    # False = Rubber Band R2 engine. R3 (True) drifts in time when pitch-shifting
    # (up to ~70 ms per minute, see docs/spike.md), which would push pitched
    # stems out of sync with the drums. R2 holds timing and is 2-3x faster.
    high_quality: bool = False
    transient_mode: str = "crisp"


@dataclass(frozen=True)
class ChunkPlan:
    index: int
    src_start: int   # inclusive, source samples
    src_end: int     # exclusive
    out_start: int   # where this chunk begins in output samples
    out_len: int     # includes the crossfade tail (except the last chunk)


def stretch(audio: np.ndarray, sr: int, semitones: float, tempo: float,
            settings: RenderSettings = RenderSettings()) -> np.ndarray:
    """audio: (channels, n) float32. Returns (channels, ~n/tempo)."""
    if semitones == 0 and tempo == 1.0:
        return audio.astype(np.float32, copy=True)
    return time_stretch(np.ascontiguousarray(audio, dtype=np.float32), float(sr),
                        stretch_factor=float(tempo),
                        pitch_shift_in_semitones=float(semitones),
                        high_quality=settings.high_quality,
                        transient_mode=settings.transient_mode)


@functools.lru_cache(maxsize=256)
def measure_offset(sr: int, semis: float, tempo: float, settings: RenderSettings) -> int:
    """Constant delay (output samples, + = late) Rubber Band adds for these
    settings. It is a few ms and differs per (semis, tempo), which would misalign
    pitched stems vs drums and HQ chunks vs the realtime path. Measured once on
    a click track by envelope cross-correlation."""
    if semis == 0 and tempo == 1.0:
        return 0
    rng = np.random.default_rng(0)
    n = int(6 * sr)
    x = np.zeros(n, np.float32)
    pos = np.cumsum(rng.uniform(0.12, 0.3, 40) * sr).astype(int)
    pos = pos[(pos > sr // 2) & (pos < n - sr // 2)]
    m = int(0.02 * sr)
    for p in pos:
        x[p:p + m] += rng.standard_normal(m) * np.exp(-np.arange(m) / (0.003 * sr)) * 0.5
    y = stretch(np.stack([x, x]), sr, semis, tempo, settings)[0]
    ideal = np.zeros(len(y), np.float32)
    for p in pos:
        q = out_length(p, tempo)
        ideal[q:q + m] += np.exp(-np.arange(min(m, len(ideal) - q)) / (0.003 * sr))
    w = np.ones(1024, np.float32) / 1024
    a = np.convolve(ideal, w, "same")
    b = np.convolve(np.abs(y), w, "same")
    max_lag = int(0.03 * sr)
    s, e = max_lag + int(0.3 * sr / tempo), len(a) - max_lag - int(0.3 * sr / tempo)
    c = np.correlate(b[s - max_lag:e + max_lag], a[s:e], "valid")
    return int(np.argmax(c)) - max_lag


def stretch_aligned(audio: np.ndarray, sr: int, semis: float, tempo: float,
                    settings: RenderSettings = RenderSettings()) -> np.ndarray:
    """stretch() with the constant offset removed and length = out_length(n)."""
    y = stretch(audio, sr, semis, tempo, settings)
    d = measure_offset(sr, semis, tempo, settings)
    n_out = out_length(audio.shape[1], tempo)
    y = y[:, d:] if d >= 0 else np.pad(y, ((0, 0), (-d, 0)))
    if y.shape[1] < n_out:
        y = np.pad(y, ((0, 0), (0, n_out - y.shape[1])))
    return np.ascontiguousarray(y[:, :n_out])


def out_length(n_src: int, tempo: float) -> int:
    return int(round(n_src / tempo))


def plan_chunks(n_src: int, sr: int, tempo: float,
                settings: RenderSettings = RenderSettings()) -> list[ChunkPlan]:
    L = max(1, int(round(settings.chunk_seconds * sr)))
    X = int(round(settings.xfade_seconds * sr))
    total_out = out_length(n_src, tempo)
    starts = list(range(0, n_src, L))
    plans = []
    for i, s in enumerate(starts):
        e = min(n_src, s + L)
        o = out_length(s, tempo)
        o_next = out_length(e, tempo)
        last = i == len(starts) - 1
        end = total_out if last else min(total_out, o_next + X)
        plans.append(ChunkPlan(i, s, e, o, end - o))
    return plans


def _equal_power(n: int) -> tuple[np.ndarray, np.ndarray]:
    t = (np.arange(n, dtype=np.float32) + 0.5) / max(n, 1)
    return np.sin(t * np.pi / 2), np.cos(t * np.pi / 2)  # fade-in, fade-out


def render_chunk(audio: np.ndarray, sr: int, plan: ChunkPlan, semitones: float, tempo: float,
                 settings: RenderSettings = RenderSettings(), *, first: bool, last: bool) -> np.ndarray:
    n_src = audio.shape[1]
    pad = int(round(settings.pad_seconds * sr))
    X = int(round(settings.xfade_seconds * sr))
    # Source window we need: the chunk, its crossfade tail, plus context padding.
    need_src_end = plan.src_start + int(np.ceil(plan.out_len * tempo))
    a = max(0, plan.src_start - pad)
    b = min(n_src, need_src_end + pad)
    y = stretch(audio[:, a:b], sr, semitones, tempo, settings)
    # Output sample k of y corresponds to source a + k*tempo (+ the constant offset).
    off = plan.out_start - out_length(a, tempo) + measure_offset(sr, semitones, tempo, settings)
    if off < 0:  # negative offset at the very start of the song
        y = np.pad(y, ((0, 0), (-off, 0)))
        off = 0
    seg = y[:, off: off + plan.out_len]
    if seg.shape[1] < plan.out_len:  # stretcher may round short at the very end
        seg = np.pad(seg, ((0, 0), (0, plan.out_len - seg.shape[1])))
    seg = seg.copy()
    fade_in, fade_out = _equal_power(X)
    if X > 0:
        if not first:
            seg[:, :X] *= fade_in
        if not last:
            seg[:, -X:] *= fade_out
    return seg


def assemble(chunks: Iterable[tuple[ChunkPlan, np.ndarray]], channels: int, total_out: int) -> np.ndarray:
    out = np.zeros((channels, total_out), dtype=np.float32)
    for plan, data in chunks:
        end = min(total_out, plan.out_start + data.shape[1])
        out[:, plan.out_start:end] += data[:, : end - plan.out_start]
    return out


def order_from(plans: list[ChunkPlan], src_pos: int) -> list[ChunkPlan]:
    """Chunks nearest the playhead first: current, then forward, then the rest."""
    cur = next((p.index for p in plans if p.src_start <= src_pos < p.src_end), 0)
    return plans[cur:] + plans[:cur][::-1]


# ---------------------------------------------------------------- cache

def cache_key(project_id: str, stem: str, source_version: str, semitones: float,
              tempo: float, settings: RenderSettings) -> str:
    payload = json.dumps({"p": project_id, "s": stem, "v": source_version,
                          "k": round(semitones, 4), "t": round(tempo, 6),
                          "cfg": asdict(settings)}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:20]


def write_atomic(path: Path, data: np.ndarray, sr: int) -> None:
    """Write (channels, n) audio so readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp.wav")
    sf.write(tmp, data.T, sr, subtype="FLOAT")
    os.replace(tmp, path)


def render_stem_chunks(audio: np.ndarray, sr: int, semitones: float, tempo: float, out_dir: Path,
                       *, src_pos: int = 0, settings: RenderSettings = RenderSettings(),
                       cancelled: Callable[[], bool] = lambda: False,
                       on_chunk: Callable[[ChunkPlan, Path], None] = lambda p, f: None) -> bool:
    """Render all chunks nearest-first into out_dir. Checks `cancelled` between
    chunks (a native stretch call cannot be interrupted). Returns False if cancelled."""
    plans = plan_chunks(audio.shape[1], sr, tempo, settings)
    for plan in order_from(plans, src_pos):
        if cancelled():
            return False
        path = out_dir / f"chunk_{plan.index:04d}.wav"
        if not path.exists():
            data = render_chunk(audio, sr, plan, semitones, tempo, settings,
                                first=plan.index == 0, last=plan.index == len(plans) - 1)
            write_atomic(path, data, sr)
        on_chunk(plan, path)
    return True
