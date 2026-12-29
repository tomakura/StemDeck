"""Stem separation: Demucs, BS-RoFormer and Stem Fission behind one interface.

Audio I/O is ffmpeg (decode, see paths.ffmpeg_exe) + soundfile (write, in project.py); torchaudio's
I/O is avoided on purpose. Models are loaded lazily and kept in memory until
unload_model(). Every model's output is returned with canonical stem names in
CANONICAL_ORDER, so callers never see per-model naming or ordering.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import threading
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

import numpy as np

# Let ops MPS lacks fall back to the CPU instead of failing (read when torch loads).
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

SAMPLE_RATE = 44100
CANONICAL_ORDER = ["vocals", "drums", "bass", "guitar", "piano", "other"]
MODELS_DIR = Path(__file__).resolve().parent.parent / "data" / "models"

# id -> description. "engine" picks the loader; "source" says where weights come from.
# Order matters: the first entry is the default when settings.default_model is null
# (chosen by listening tests, see docs/models.md).
_STEM_FISSION_URL = "https://huggingface.co/facebook/stem-fission/resolve/ae009a93ae9a4eeecc05568b55ce9f13056ca335/"
MODELS: dict[str, dict] = {
    "bs_roformer_sw": {
        "label": "BS-RoFormer SW", "engine": "bs_roformer",
        "source": {"registry": "roformer-model-bs-roformer-sw-by-jarredou"},
        "stems": ["vocals", "drums", "bass", "guitar", "piano", "other"], "size_mb": 700,
        "note": "高品質な6ステム。重みのライセンスは不明（個人利用向け）",
    },
    "stem_fission_small": {
        "label": "Stem Fission Small", "engine": "stem_fission",
        "source": {
            "encoder": {"url": _STEM_FISSION_URL + "stem-fission-v1-Small-encoder-da2aaa09.pt", "size": 1612655987,
                        "sha256": "da2aaa09c546e89a4cb7329797e0dc8c7430befb42652e62fe184f6b71b3ceee"},
            "separator": {"url": _STEM_FISSION_URL + "stem-fission-v1-Small-separator-967e9642.pt", "size": 161745483,
                          "sha256": "967e9642af28005e741453542be00846cccb0dbd58bff67c0164514f60ebcef3"},
        },
        "stems": ["vocals", "drums", "bass", "other"], "size_mb": 1692,
        "note": "高品質な4ステム。重みは MIT ライセンス",
    },
    "bs_roformer_4s": {
        "label": "BS-RoFormer MUSDB18HQ (ZFTurbo)", "engine": "bs_roformer",
        "source": {
            "ckpt": "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.12/model_bs_roformer_ep_17_sdr_9.6568.ckpt",
            "config": "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.12/config_bs_roformer_384_8_2_485100.yaml",
        },
        "stems": ["vocals", "drums", "bass", "other"], "size_mb": 503,
        "note": "MUSDB18HQ（100曲）だけで学習した4ステム",
    },
    "htdemucs_ft": {
        "label": "Demucs htdemucs_ft", "engine": "demucs", "source": "htdemucs_ft",
        "stems": ["vocals", "drums", "bass", "other"], "size_mb": 320,
        "note": "安定した定番。4モデルの合議で遅め",
    },
    "htdemucs_6s": {
        "label": "Demucs htdemucs_6s", "engine": "demucs", "source": "htdemucs_6s",
        "stems": ["vocals", "drums", "bass", "guitar", "piano", "other"], "size_mb": 55,
        "note": "実験的。ピアノの精度は低め",
    },
}
# Defaults when a client only says how many stems it wants.
DEFAULT_FOR_COUNT = {4: "stem_fission_small", 6: "bs_roformer_sw"}

# Per-model stem names -> canonical names.
STEM_ALIASES = {"vocal": "vocals", "voice": "vocals", "drum": "drums", "accompaniment": "other"}


class Cancelled(Exception):
    pass


def public_models() -> dict[str, dict]:
    """What /api/separation/models returns."""
    return {mid: {k: m[k] for k in ("label", "stems", "size_mb", "note")} for mid, m in MODELS.items()}


def resolve_model(model: str | int) -> str:
    if isinstance(model, int) or (isinstance(model, str) and model.isdigit()):
        n = int(model)
        if n not in DEFAULT_FOR_COUNT:
            raise ValueError(f"stems must be one of {sorted(DEFAULT_FOR_COUNT)}")
        return DEFAULT_FOR_COUNT[n]
    if model not in MODELS:
        raise ValueError(f"unknown model {model!r}; choose from {sorted(MODELS)}")
    return model


def canonicalize(stems: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    out = {STEM_ALIASES.get(k.lower(), k.lower()): v for k, v in stems.items()}
    unknown = set(out) - set(CANONICAL_ORDER)
    if unknown:
        raise RuntimeError(f"model produced unexpected stems: {sorted(unknown)}")
    return {k: out[k] for k in CANONICAL_ORDER if k in out}


def decode(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Any ffmpeg-readable file -> (2, n) float32 at sample_rate.

    Mono is duplicated to both channels (ffmpeg's default upmix is -3 dB);
    more than two channels are downmixed by ffmpeg."""
    from .paths import ffmpeg_exe
    ffmpeg = ffmpeg_exe()
    # No ffprobe in the bundled ffmpeg: read the channel layout from ffmpeg's banner.
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    probe = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-i", str(path)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=flags)
    m = re.search(r"Audio:[^\n]*?,\s*\d+ Hz,\s*([^,\n]+)", probe.stderr)
    mono = bool(m) and m.group(1).strip() in ("mono", "1 channels")
    channel_args = ["-af", "pan=stereo|c0=c0|c1=c0"] if mono else ["-ac", "2"]
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-i", str(path), *channel_args,
           "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(sample_rate), "-"]
    proc = subprocess.run(cmd, capture_output=True, creationflags=flags)
    if proc.returncode != 0:
        raise ValueError(f"could not decode audio: {proc.stderr.decode(errors='replace').strip()[:300]}")
    audio = np.frombuffer(proc.stdout, dtype=np.float32).reshape(-1, 2).T.copy()
    if audio.shape[1] == 0:
        raise ValueError("no audio found in file")
    return audio


# ---------------------------------------------------------------- model cache

_models: dict[str, object] = {}
_models_lock = threading.Lock()


def load_model(model_id: str):
    model_id = resolve_model(model_id)
    with _models_lock:
        if model_id not in _models:
            spec = MODELS[model_id]
            loader = {"demucs": _load_demucs, "bs_roformer": _load_roformer,
                      "stem_fission": _load_stem_fission}[spec["engine"]]
            _models[model_id] = loader(model_id, spec)
        return _models[model_id]


def unload_model(model_id: str) -> None:
    with _models_lock:
        _models.pop(model_id, None)
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass


def default_device() -> str:
    """CUDA (NVIDIA), then MPS (Apple Silicon GPU), else CPU."""
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def separate(audio: np.ndarray, model: str | int, *,
             device: str | None = None,
             on_progress: Callable[[float], None] = lambda p: None,
             cancelled: Callable[[], bool] = lambda: False) -> dict[str, np.ndarray]:
    """(2, n) float32 at 44.1 kHz -> {canonical stem: (2, n) float32}.

    `model` is a model id, or 4 / 6 for the default model with that many stems."""
    import torch
    model_id = resolve_model(model)
    spec = MODELS[model_id]
    loaded = load_model(model_id)
    device = device or default_device()
    run = {"demucs": _separate_demucs, "bs_roformer": _separate_roformer,
           "stem_fission": _separate_stem_fission}[spec["engine"]]
    out = canonicalize(run(loaded, audio, device, on_progress, cancelled))
    if cancelled():
        raise Cancelled()
    on_progress(1.0)
    for v in out.values():
        assert v.shape == audio.shape, (v.shape, audio.shape)
    return out


# ---------------------------------------------------------------- Demucs

def _load_demucs(model_id: str, spec: dict):
    from demucs.pretrained import get_model as demucs_get_model
    model = demucs_get_model(spec["source"])  # downloads weights on first use
    model.eval()
    if model.samplerate != SAMPLE_RATE:
        raise RuntimeError(f"{model_id} expects {model.samplerate} Hz")
    return model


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


def _separate_demucs(model, audio, device, on_progress, cancelled) -> dict[str, np.ndarray]:
    import torch
    from demucs.apply import BagOfModels, apply_model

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
        sources = apply_model(model, wav[None], device=device, shifts=1, split=True,
                              overlap=0.25, progress=True, num_workers=0)[0]
    sources = sources * std + mean
    return {src: sources[i].cpu().numpy().astype(np.float32) for i, src in enumerate(model.sources)}


# ---------------------------------------------------------------- BS-RoFormer

def _download(url: str, dest: Path, sha256: str | None = None) -> Path:
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=60) as r, tmp.open("wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    if sha256 and sha256_of(tmp) != sha256:
        tmp.unlink()
        raise RuntimeError(f"checksum mismatch for {dest.name}")
    tmp.replace(dest)
    return dest


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _load_roformer(model_id: str, spec: dict):
    import torch
    import yaml
    from bs_roformer.inference import SafeLoaderWithTuple
    from bs_roformer.utils import get_model_from_config
    from ml_collections import ConfigDict

    src = spec["source"]
    if "registry" in src:
        from bs_roformer import ensure_model_assets
        ckpt, cfg = ensure_model_assets(src["registry"])  # sha256-verified download
    else:
        d = MODELS_DIR / model_id
        ckpt = _download(src["ckpt"], d / Path(src["ckpt"]).name)
        cfg = _download(src["config"], d / Path(src["config"]).name)
    with open(cfg, encoding="utf-8") as f:
        config = ConfigDict(yaml.load(f, Loader=SafeLoaderWithTuple))
    model = _build_roformer(config, get_model_from_config)
    state = torch.load(ckpt, map_location="cpu", weights_only=True)
    model.load_state_dict(state.get("state_dict", state) if isinstance(state, dict) else state)
    model.eval()
    sr = getattr(getattr(config, "audio", None), "sample_rate", SAMPLE_RATE) if hasattr(config, "audio") else SAMPLE_RATE
    if sr != SAMPLE_RATE:
        raise RuntimeError(f"{model_id} expects {sr} Hz")
    return {"model": model, "config": config, "device": None}


def _build_roformer(config, get_model_from_config):
    """bs_roformer's BSRoformer drops `mlp_expansion_factor` (always 4), but
    ZFTurbo's MUSDB18HQ config uses 2. Inject it into the mask estimators while
    the model is constructed."""
    import bs_roformer.bs_roformer as arch
    factor = int(config.model.get("mlp_expansion_factor", 4))
    if factor == 4:
        return get_model_from_config("bs_roformer", config)
    original = arch.MaskEstimator

    class _MaskEstimator(original):
        def __init__(self, *args, **kwargs):
            kwargs["mlp_expansion_factor"] = factor
            super().__init__(*args, **kwargs)

    arch.MaskEstimator = _MaskEstimator
    try:
        return get_model_from_config("bs_roformer", config)
    finally:
        arch.MaskEstimator = original


def _separate_roformer(loaded, audio, device, on_progress, cancelled) -> dict[str, np.ndarray]:
    """Chunked overlap-add like bs_roformer.utils.demix_track (MIT), with
    progress and cancellation between chunks."""
    import torch
    import torch.nn.functional as F

    model, config = loaded["model"], loaded["config"]
    if loaded["device"] != device:
        model.to(device)
        loaded["device"] = device
    C = int(getattr(config.inference, "chunk_size", None) or getattr(config.audio, "chunk_size"))
    N = int(getattr(config.inference, "num_overlap", 2))
    step = C // N
    fade = C // 10
    border = C - step
    instruments = list(config.training.instruments)
    target = getattr(config.training, "target_instrument", None)
    if target:
        instruments = [target]

    mix = torch.from_numpy(audio)
    n = mix.shape[1]
    padded = n > 2 * border and border > 0
    if padded:
        mix = F.pad(mix, (border, border), mode="reflect")
    total = mix.shape[1]

    window = torch.ones(C)
    window[:fade] = torch.linspace(0, 1, fade)
    window[-fade:] = torch.linspace(1, 0, fade)
    window = window.to(device)

    result = torch.zeros((len(instruments), 2, total), dtype=torch.float32, device=device)
    counter = torch.zeros((1, 1, total), dtype=torch.float32, device=device)
    mix = mix.to(device)
    starts = list(range(0, total, step))
    autocast = torch.autocast("cuda", dtype=torch.float16) if device.startswith("cuda") else torch.autocast("cpu", enabled=False)
    with torch.inference_mode(), autocast:
        for k, i in enumerate(starts):
            if cancelled():
                raise Cancelled()
            part = mix[:, i:i + C]
            length = part.shape[-1]
            if length < C:
                mode = "reflect" if length > C // 2 + 1 else "constant"
                part = F.pad(part, (0, C - length), mode=mode)
            x = model(part.unsqueeze(0))[0].float()
            w = window.clone()
            if i == 0:
                w[:fade] = 1
            if i + C >= total:
                w[-fade:] = 1
            result[..., i:i + length] += x[..., :length] * w[:length]
            counter[..., i:i + length] += w[:length]
            on_progress((k + 1) / len(starts))
    est = (result / counter).cpu().numpy()
    np.nan_to_num(est, copy=False, nan=0.0)
    if padded:
        est = est[..., border:-border]
    return {name: est[j].astype(np.float32) for j, name in enumerate(instruments)}


# ---------------------------------------------------------------- Stem Fission

def _load_stem_fission(model_id: str, spec: dict):
    from . import stem_fission as sf
    paths = {part: _download(f["url"], MODELS_DIR / model_id / Path(f["url"]).name, f["sha256"])
             for part, f in spec["source"].items()}
    return {"encoder": sf.load(sf.AudioEncoder, sf.ENCODER, paths["encoder"]),
            "separator": sf.load(sf.Separator, sf.SEPARATOR, paths["separator"]), "device": None}


def _separate_stem_fission(loaded, audio, device, on_progress, cancelled) -> dict[str, np.ndarray]:
    """Upstream's "medium" quality: 8 s chunks, each sample covered by two. Four
    chunks per sample take twice as long for no measurable gain (docs/models.md)."""
    import torch
    import torch.nn.functional as F
    from .stem_fission import CHUNK_LENGTH as C, STEMS

    encoder, separator = loaded["encoder"], loaded["separator"]
    if loaded["device"] != device:
        dtype = torch.bfloat16 if device.startswith("cuda") else torch.float32
        encoder.to(device, dtype)
        separator.to(device, dtype)
        loaded["device"] = device
    step = C // 2
    fade = C // 10
    n = audio.shape[1]
    border = C - step if n > 2 * (C - step) else 0
    mix = F.pad(torch.from_numpy(audio), (border, border), mode="reflect")
    total = mix.shape[1]
    starts = range(0, border + n, step)  # a chunk starting past the song would hold only padding

    result = torch.zeros(len(STEMS), 2, total)
    counter = torch.zeros(total)
    with torch.inference_mode():
        for k, i in enumerate(starts):
            if cancelled():
                raise Cancelled()
            part = mix[:, i:i + C].to(device)[None]
            length = part.shape[-1]
            features = encoder(part)  # sees only real audio, not the padding below
            part = F.pad(part, (0, C - length), mode="reflect" if length > C // 2 else "constant")
            x = separator(part, features)[0, ..., :length].cpu()
            w = torch.ones(length)
            if i > 0:
                w[:fade] = torch.linspace(0, 1, fade)[:length]
            if i + C < total:
                w[-fade:] = torch.linspace(1, 0, fade)
            result[..., i:i + length] += x * w
            counter[i:i + length] += w
            on_progress((k + 1) / len(starts))
    est = (result / counter)[..., border:border + n].numpy()
    return {name: est[j] for j, name in enumerate(STEMS)}
