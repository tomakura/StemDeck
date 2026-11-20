"""Render HQ chunks + a one-shot render for the spike switch page.

    uv run python scripts/spike_render.py [input.(wav|mp3|...)] --semis 3 --tempo 1.0
Without an input, a synthetic test signal is used. Output: frontend/spike/out/
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend import render as R  # noqa: E402

SR = 44100
OUT = ROOT / "frontend" / "spike" / "out"


def decode(path: Path, start: float, seconds: float) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-ss", str(start), "-t", str(seconds), "-i", str(path),
           "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"]
    raw = subprocess.run(cmd, check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy()


def synthetic(seconds: float) -> np.ndarray:
    rng = np.random.default_rng(3)
    t = np.arange(int(seconds * SR)) / SR
    chord = sum(0.07 * np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6))
    melody_f = 440 * 2 ** (np.floor(t * 2) % 5 / 12)
    melody = 0.08 * np.sin(2 * np.pi * np.cumsum(melody_f) / SR)
    hits = np.zeros_like(t)
    for s in np.arange(0, seconds, 0.25):
        i, n = int(s * SR), int(0.04 * SR)
        hits[i:i + n] += rng.standard_normal(min(n, len(t) - i)) * np.exp(-np.arange(min(n, len(t) - i)) / (0.008 * SR)) * 0.25
    x = chord + melody + hits
    return np.stack([x, 0.95 * x]).astype(np.float32)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", nargs="?")
    ap.add_argument("--semis", type=float, default=3.0)
    ap.add_argument("--tempo", type=float, default=1.0)
    ap.add_argument("--start", type=float, default=30.0, help="seconds into the input")
    ap.add_argument("--seconds", type=float, default=40.0)
    ap.add_argument("--chunk", type=float, default=8.0)
    args = ap.parse_args()

    audio = decode(Path(args.input), args.start, args.seconds) if args.input else synthetic(args.seconds)
    settings = R.RenderSettings(chunk_seconds=args.chunk)
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "chunks").mkdir(parents=True)
    sf.write(OUT / "source.wav", audio.T, SR, subtype="FLOAT")
    sf.write(OUT / "full.wav", R.stretch_aligned(audio, SR, args.semis, args.tempo, settings).T, SR, subtype="FLOAT")
    chunks = []
    R.render_stem_chunks(audio, SR, args.semis, args.tempo, OUT / "chunks", settings=settings,
                         on_chunk=lambda p, f: chunks.append(p))
    chunks.sort(key=lambda p: p.index)
    manifest = {
        "sr": SR, "semis": args.semis, "tempo": args.tempo, "xfade": settings.xfade_seconds,
        "source": "source.wav", "full": "full.wav",
        "chunks": [{"index": p.index, "out_start": p.out_start, "out_len": p.out_len,
                    "file": f"chunks/chunk_{p.index:04d}.wav"} for p in chunks],
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"wrote {len(chunks)} chunks to {OUT}")


if __name__ == "__main__":
    main()
