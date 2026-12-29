"""Separation model weights: where they live, whether they are present,
downloading them with progress, and deleting them.

Each model maps to a list of files (url, destination, optional sha256):
- Demucs: torch hub checkpoints (~/.cache/torch/hub/checkpoints), named
  <sig>-<sha256 prefix>.th as demucs/torch expect, so demucs.get_model finds them.
- bs-roformer-infer registry models: its cache dir (BS_ROFORMER_MODELS_PATH or
  ~/.cache/bs-roformer-infer)/<slug>/; the config ships with the package.
- Direct URLs (ZFTurbo, Stem Fission): <data>/models/<model id>/.
"""
from __future__ import annotations

import hashlib
import shutil
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import separation
from .paths import torch_checkpoints_dir

USER_AGENT = "StemDeck/0.1"


class DownloadCancelled(Exception):
    pass


@dataclass(frozen=True)
class WeightFile:
    url: str | None   # None: produced locally (e.g. a config copied from the package)
    dest: Path
    sha256: str | None = None       # full digest
    sha256_prefix: str | None = None  # torch hub style: digest starts with this
    size: int | None = None


def _demucs_files(spec: dict) -> list[WeightFile]:
    import yaml
    from demucs.pretrained import REMOTE_ROOT, _parse_remote_files
    urls = _parse_remote_files(REMOTE_ROOT / "files.txt")
    bag = yaml.safe_load((REMOTE_ROOT / f"{spec['source']}.yaml").read_text(encoding="utf-8"))
    out = []
    for sig in bag["models"]:
        url = urls[sig]
        name = url.rsplit("/", 1)[1]
        out.append(WeightFile(url, torch_checkpoints_dir() / name, sha256_prefix=name.split("-")[1].split(".")[0]))
    return out


def _registry_files(spec: dict) -> list[WeightFile]:
    from bs_roformer.download import MODEL_REGISTRY, _checkpoint_url, _expected_checksum, default_models_dir
    entry = MODEL_REGISTRY.get(spec["source"]["registry"])
    d = default_models_dir() / entry.slug
    sha, size = _expected_checksum(entry.checkpoint)
    return [WeightFile(_checkpoint_url(entry), d / entry.checkpoint, sha256=sha, size=size),
            WeightFile(None, d / entry.config)]


def _direct_files(model_id: str, spec: dict) -> list[WeightFile]:
    d = separation.MODELS_DIR / model_id
    src = spec["source"]
    return [WeightFile(src["ckpt"], d / Path(src["ckpt"]).name), WeightFile(src["config"], d / Path(src["config"]).name)]


def _stem_fission_files(model_id: str, spec: dict) -> list[WeightFile]:
    d = separation.MODELS_DIR / model_id
    return [WeightFile(f["url"], d / Path(f["url"]).name, sha256=f["sha256"], size=f["size"])
            for f in spec["source"].values()]


def files_for(model_id: str) -> list[WeightFile]:
    model_id = separation.resolve_model(model_id)
    spec = separation.MODELS[model_id]
    if spec["engine"] == "demucs":
        return _demucs_files(spec)
    if spec["engine"] == "stem_fission":
        return _stem_fission_files(model_id, spec)
    if "registry" in spec["source"]:
        return _registry_files(spec)
    return _direct_files(model_id, spec)


def status(model_id: str) -> dict:
    files = files_for(model_id)
    present = [f for f in files if f.dest.is_file() and f.dest.stat().st_size > 0]
    return {"downloaded": len(present) == len(files),
            "bytes": sum(f.dest.stat().st_size for f in present)}


def all_status() -> dict[str, dict]:
    return {mid: status(mid) for mid in separation.MODELS}


def _verify(f: WeightFile, path: Path) -> None:
    if f.sha256 is None and f.sha256_prefix is None:
        return
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    digest = h.hexdigest()
    if (f.sha256 and digest != f.sha256) or (f.sha256_prefix and not digest.startswith(f.sha256_prefix)):
        raise RuntimeError(f"checksum mismatch for {path.name}")


def _fetch(f: WeightFile, on_bytes: Callable[[int, int | None], None], cancelled: Callable[[], bool]) -> None:
    f.dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.dest.with_name(f.dest.name + ".part")
    req = urllib.request.Request(f.url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, tmp.open("wb") as out:
            total = int(r.headers.get("content-length") or 0) or f.size
            got = 0
            while chunk := r.read(1 << 20):
                if cancelled():
                    raise DownloadCancelled()
                out.write(chunk)
                got += len(chunk)
                on_bytes(got, total)
        _verify(f, tmp)
        tmp.replace(f.dest)
    finally:
        tmp.unlink(missing_ok=True)


def ensure(model_id: str, on_progress: Callable[[float], None] = lambda p: None,
           cancelled: Callable[[], bool] = lambda: False) -> None:
    """Download whatever is missing for the model. Progress 0..1 over the missing bytes."""
    model_id = separation.resolve_model(model_id)
    missing = [f for f in files_for(model_id) if not (f.dest.is_file() and f.dest.stat().st_size > 0)]
    if not missing:
        return
    # weight progress by expected size; fall back to the catalogue size for the big file
    approx = separation.MODELS[model_id].get("size_mb") or 100
    expected = [f.size or (approx * 2**20 if i == 0 else 2**20) for i, f in enumerate(missing)]
    total = float(sum(expected))
    done = 0.0
    for f, exp in zip(missing, expected):
        if f.url is None:
            _local_config(model_id, f)
        else:
            _fetch(f, lambda got, tot, base=done, e=exp: on_progress(min(1.0, (base + min(got, tot or e) / (tot or e) * e) / total)), cancelled)
        done += exp
        on_progress(min(1.0, done / total))


def _local_config(model_id: str, f: WeightFile) -> None:
    """Registry configs ship inside bs-roformer-infer (or come from its config URL)."""
    from bs_roformer.download import MODEL_REGISTRY, _download_config
    entry = MODEL_REGISTRY.get(separation.MODELS[model_id]["source"]["registry"])
    if not _download_config(entry, f.dest.parent, force=False):
        raise RuntimeError(f"could not obtain config for {model_id}")


def delete(model_id: str) -> int:
    """Remove the model's files (and unload it). Returns bytes freed."""
    model_id = separation.resolve_model(model_id)
    separation.unload_model(model_id)
    freed = 0
    for f in files_for(model_id):
        if f.dest.is_file():
            freed += f.dest.stat().st_size
            f.dest.unlink()
    spec = separation.MODELS[model_id]
    if spec["engine"] != "demucs":  # own folders: drop them if now empty
        d = files_for(model_id)[0].dest.parent
        if d.is_dir() and not any(d.iterdir()):
            shutil.rmtree(d, ignore_errors=True)
    return freed
