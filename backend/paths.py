"""Where StemDeck keeps its data, and the external tools it needs.

Data (projects, settings, directly downloaded model weights) lives in
$STEMDECK_DATA_DIR if set (the Windows launcher points it at
%LOCALAPPDATA%\\StemDeck\\data, the macOS app at ~/Library/Application
Support/StemDeck/data), else in <repo>/data for development.

Demucs (torch hub) and bs-roformer-infer weights stay in those libraries'
standard caches under ~/.cache, so a development checkout and the installed
app share one copy; model_store knows where they are to show and delete them.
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


def configure_model_dir(data: Path) -> None:
    """Directly downloaded weights (e.g. the ZFTurbo 4-stem model) go to <data>/models."""
    from . import separation
    separation.MODELS_DIR = data / "models"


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
