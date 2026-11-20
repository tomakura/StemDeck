"""Where StemDeck keeps its data, and the external tools it needs.

Data (projects, settings, model weights) lives in $STEMDECK_DATA_DIR if set
(the installed launcher points it at %LOCALAPPDATA%\\StemDeck\\data), else in
<repo>/data for development. Model caches of torch hub (Demucs) and
bs-roformer-infer are redirected under <data>/models so the model manager can
see and delete them.
"""
from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    env = os.environ.get("STEMDECK_DATA_DIR")
    return Path(env) if env else ROOT / "data"


def configure_model_caches(data: Path) -> None:
    """Point third-party model caches under <data>/models. Call before torch is imported."""
    models = data / "models"
    os.environ.setdefault("TORCH_HOME", str(models / "torch"))
    os.environ.setdefault("BS_ROFORMER_MODELS_PATH", str(models / "bs-roformer"))
    from . import separation
    separation.MODELS_DIR = models


def torch_checkpoints_dir() -> Path:
    home = os.environ.get("TORCH_HOME") or str(Path.home() / ".cache" / "torch")
    return Path(home) / "hub" / "checkpoints"


@lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    """ffmpeg on PATH if there is one, else the binary shipped with imageio-ffmpeg."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()
