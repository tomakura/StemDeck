"""Mixdown export: the project's current mix rendered offline at full quality.

Each audible stem is time-stretched / pitch-shifted in one pass with Rubber
Band R2 (render.stretch_aligned: no drift, constant offset removed, so stems
stay sample-aligned), scaled by its fader, summed, scaled by the master fader
and written as 24-bit WAV. Mute/solo/key-follow follow the mixer exactly like
the realtime engine does.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from . import render


def db_to_gain(db: float) -> float:
    return 0.0 if db <= -60 else float(10 ** (db / 20))


def audible_stems(mixer: dict) -> dict[str, float]:
    """name -> linear gain for stems that are heard (solo wins over mute-less stems)."""
    stems = mixer["stems"]
    any_solo = any(s.get("solo") for s in stems.values())
    out = {}
    for name, s in stems.items():
        if s.get("mute") or (any_solo and not s.get("solo")):
            continue
        g = db_to_gain(float(s.get("gain_db", 0.0)))
        if g > 0:
            out[name] = g
    return out


def mixdown(stems: dict[str, np.ndarray], sr: int, project: dict, *,
            on_progress: Callable[[float], None] = lambda p: None,
            cancelled: Callable[[], bool] = lambda: False) -> np.ndarray | None:
    """(channels, n) stems -> (channels, n / tempo) mix. None if cancelled."""
    mixer, key, tempo = project["mixer"], int(project["key"]), float(project["tempo"])
    n_src = max(a.shape[1] for a in stems.values())
    channels = max(a.shape[0] for a in stems.values())
    out = np.zeros((channels, render.out_length(n_src, tempo)), dtype=np.float32)
    heard = audible_stems(mixer)
    for i, (name, gain) in enumerate(heard.items()):
        if cancelled():
            return None
        semis = key if mixer["stems"][name].get("key_follow", True) else 0
        y = render.stretch_aligned(stems[name], sr, semis, tempo)
        n = min(out.shape[1], y.shape[1])
        out[: y.shape[0], :n] += gain * y[:, :n]
        on_progress((i + 1) / max(1, len(heard)))
    out *= db_to_gain(float(mixer.get("master_db", 0.0)))
    return out


NORMALIZE_CEILING_DB = -1.0


def peak_db(audio: np.ndarray) -> float:
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    return 20 * np.log10(peak) if peak > 0 else -120.0


def prevent_clipping(audio: np.ndarray, ceiling_db: float = NORMALIZE_CEILING_DB) -> tuple[np.ndarray, float]:
    """Scale the whole mix down so its peak sits at ceiling_db if it is louder.
    Returns (audio, gain_db applied, <= 0). Quieter mixes are left untouched."""
    over = peak_db(audio) - ceiling_db
    if over <= 0:
        return audio, 0.0
    return audio * np.float32(10 ** (-over / 20)), -over


def write_wav(path: Path, audio: np.ndarray, sr: int, bit_depth: int = 24) -> float:
    """Write PCM WAV (clipping at full scale) and return the pre-clip peak in dBFS."""
    subtype = {16: "PCM_16", 24: "PCM_24"}[bit_depth]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.partial.wav")
    sf.write(tmp, np.clip(audio, -1.0, 1.0).T, sr, subtype=subtype)
    tmp.replace(path)
    return peak_db(audio)


def validate_target(path_str: str) -> Path:
    path = Path(path_str)
    if not path.is_absolute():
        raise ValueError("export path must be absolute")
    if path.suffix.lower() != ".wav":
        path = path.with_suffix(".wav")
    if not path.parent.is_dir():
        raise ValueError("folder does not exist")
    return path
