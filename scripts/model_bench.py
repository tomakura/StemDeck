"""Benchmark separation models on one song and write a listening excerpt.

    uv run python scripts/model_bench.py "<song>" [--models htdemucs_ft,htdemucs_6s,bs_roformer_sw,bs_roformer_4s,stem_fission_small]
                                         [--excerpt 60:100]

Per model: wall time (model already loaded and warm), peak VRAM, length check,
and residual (mix - sum of stems). Excerpts go to frontend/spike/models/ with a
manifest.json for frontend/spike/models.html.
"""
from __future__ import annotations

import argparse
import gc
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend import separation as S  # noqa: E402

OUT = ROOT / "frontend" / "spike" / "models"


def run(model_id: str, audio: np.ndarray) -> tuple[dict, float, float, float]:
    """-> (stems, load seconds, separate seconds, peak VRAM GiB)."""
    torch.cuda.empty_cache()
    t0 = time.perf_counter()
    S.load_model(model_id)
    t1 = time.perf_counter()
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    stems = S.separate(audio, model_id)
    torch.cuda.synchronize()
    t2 = time.perf_counter()
    peak = torch.cuda.max_memory_allocated() / 2**30
    return stems, t1 - t0, t2 - t1, peak


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--models", default="htdemucs_ft,htdemucs_6s,bs_roformer_sw,bs_roformer_4s,stem_fission_small")
    ap.add_argument("--excerpt", default="60:100", help="start:end seconds")
    args = ap.parse_args()

    audio = S.decode(Path(args.song))
    sr = S.SAMPLE_RATE
    a, b = (int(float(x) * sr) for x in args.excerpt.split(":"))
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    sf.write(OUT / "mix.wav", audio[:, a:b].T, sr, subtype="PCM_16")
    print(f"song: {audio.shape[1] / sr:.1f}s")

    manifest = {"song": Path(args.song).name, "excerpt": [a / sr, b / sr], "mix": "mix.wav", "models": []}
    for mid in args.models.split(","):
        stems, load_s, sep_s, peak = run(mid, audio)
        lengths_ok = all(v.shape == audio.shape for v in stems.values())
        resid = audio - sum(stems.values())
        resid_db = 10 * np.log10(np.mean(resid ** 2) / np.mean(audio ** 2) + 1e-12)
        d = OUT / mid
        d.mkdir()
        for name, v in stems.items():
            sf.write(d / f"{name}.wav", np.clip(v[:, a:b], -1, 1).T, sr, subtype="PCM_16")
        row = {"id": mid, "label": S.MODELS[mid]["label"], "stems": list(stems),
               "load_s": round(load_s, 1), "separate_s": round(sep_s, 1),
               "realtime_x": round(audio.shape[1] / sr / sep_s, 1), "peak_vram_gib": round(peak, 2),
               "lengths_ok": lengths_ok, "residual_db": round(float(resid_db), 1)}
        manifest["models"].append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        S.unload_model(mid)
        del stems, resid
        gc.collect()
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
