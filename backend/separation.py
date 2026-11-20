"""Stem separation with Demucs.

Audio I/O is ffmpeg (decode) + soundfile (write, in project.py); torchaudio's
I/O is avoided on purpose. Models are loaded lazily and kept in memory.
"""
from __future__ import annotations

import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

import numpy as np

SAMPLE_RATE = 44100
MODELS = {4: "htdemucs_ft", 6: "htdemucs_6s"}


class Cancelled(Exception):
    pass


def decode(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Any ffmpeg-readable file -> (2, n) float32 at sample_rate.

    Mono is duplicated to both channels (ffmpeg's default upmix is -3 dB);
    more than two channels are downmixed by ffmpeg."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "stream=channels", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True)
    mono = probe.stdout.strip() == "1"
    channel_args = ["-af", "pan=stereo|c0=c0|c1=c0"] if mono else ["-ac", "2"]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), *channel_args,
           "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(sample_rate), "-"]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise ValueError(f"could not decode audio: {proc.stderr.decode(errors='replace').strip()[:300]}")
    audio = np.frombuffer(proc.stdout, dtype=np.float32).reshape(-1, 2).T.copy()
    if audio.shape[1] == 0:
        raise ValueError("no audio found in file")
    return audio


_models: dict[str, object] = {}
_models_lock = threading.Lock()


def get_model(name: str):
    from demucs.pretrained import get_model as demucs_get_model
    with _models_lock:
        if name not in _models:
            model = demucs_get_model(name)  # downloads weights on first use
            model.eval()
            _models[name] = model
        return _models[name]


@contextmanager
def _progress_hook(on_progress: Callable[[float], None], cancelled: Callable[[], bool]):
    """demucs.apply reports progress only through tqdm; swap in a shim that
    forwards it and aborts (by raising) when cancelled."""
    import demucs.apply as apply_mod
    original = apply_mod.tqdm

    class _Shim:
        @staticmethod
        def tqdm(iterable, **_kw):
            items = list(iterable)
            for i, item in enumerate(items):
                if cancelled():
                    raise Cancelled()
                yield item
                on_progress((i + 1) / len(items))

    apply_mod.tqdm = _Shim
    try:
        yield
    finally:
        apply_mod.tqdm = original


def separate(audio: np.ndarray, stem_count: int, *,
             device: str | None = None,
             on_progress: Callable[[float], None] = lambda p: None,
             cancelled: Callable[[], bool] = lambda: False) -> dict[str, np.ndarray]:
    """(2, n) float32 at 44.1 kHz -> {stem name: (2, n) float32}.

    Progress covers every sub-model of a bag (htdemucs_ft runs four)."""
    import torch
    from demucs.apply import BagOfModels, apply_model

    name = MODELS[stem_count]
    model = get_model(name)
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    if model.samplerate != SAMPLE_RATE:
        raise RuntimeError(f"{name} expects {model.samplerate} Hz")

    wav = torch.from_numpy(audio)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    wav = (wav - mean) / std  # same normalisation as demucs' own CLI

    subs = list(model.models) if isinstance(model, BagOfModels) else [model]
    done = [0]

    def report(fraction: float) -> None:
        # A bag runs apply_model once per sub-model, each with its own tqdm pass.
        on_progress(min(1.0, (done[0] + fraction) / len(subs)))
        if fraction >= 1.0:
            done[0] += 1

    with torch.inference_mode(), _progress_hook(report, cancelled):
        # progress=True makes apply_model iterate through (our) tqdm shim.
        sources = apply_model(model, wav[None], device=device, shifts=1, split=True,
                              overlap=0.25, progress=True, num_workers=0)[0]
    sources = sources * std + mean
    if cancelled():
        raise Cancelled()
    on_progress(1.0)
    out = {src: sources[i].cpu().numpy().astype(np.float32) for i, src in enumerate(model.sources)}
    for v in out.values():
        assert v.shape == audio.shape, (v.shape, audio.shape)
    return out
