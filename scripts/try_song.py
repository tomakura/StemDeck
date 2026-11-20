"""Run the real import pipeline (store -> separate -> save -> analyze) on one file.

    uv run python scripts/try_song.py <audio> [--stems 4 6]
Projects land in data/ exactly as the app would create them.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import analysis, separation  # noqa: E402
from backend.project import ProjectStore  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("audio", type=Path)
    ap.add_argument("--stems", type=int, nargs="+", default=[4, 6])
    args = ap.parse_args()

    store = ProjectStore(ROOT / "data")
    t0 = time.perf_counter()
    audio = separation.decode(args.audio)
    print(f"decoded {audio.shape} in {time.perf_counter() - t0:.1f}s", flush=True)

    for n in args.stems:
        project = store.create(args.audio, n, separation.MODELS[n])
        pid = project["id"]
        t = time.perf_counter()
        last = [-1]

        def prog(p: float) -> None:
            pct = int(p * 100)
            if pct // 10 != last[0] // 10:
                print(f"  [{n} stems] {pct}%", flush=True)
            last[0] = pct

        stems = separation.separate(audio, n, on_progress=prog, cancelled=lambda: False)
        sep_s = time.perf_counter() - t
        store.save_stems(pid, stems, separation.SAMPLE_RATE)
        lens = {k: v.shape[-1] for k, v in stems.items()}
        print(f"{n} stems: separated in {sep_s:.1f}s, project {pid}, lengths {lens} (source {audio.shape[-1]})",
              flush=True)

        t = time.perf_counter()
        result = analysis.analyze(stems, separation.SAMPLE_RATE)
        store.set_analysis(pid, "ready", result=result)
        summary = {k: v for k, v in result.items() if k != "beats"}
        summary["beats_count"] = len(result.get("beats", []))
        print(f"{n} stems: analyzed in {time.perf_counter() - t:.1f}s", flush=True)
        print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)


if __name__ == "__main__":
    main()
