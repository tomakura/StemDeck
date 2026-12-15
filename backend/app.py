"""StemDeck entry point.

    uv run python -m backend.app             # desktop window (pywebview)
    uv run python -m backend.app --dev       # window on the Vite dev server
    uv run python -m backend.app --no-window # server only, prints the URL
"""
from __future__ import annotations

import argparse
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

from .paths import configure_model_dir, data_dir
from .server import create_app

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "frontend" / "dist"
VITE_ORIGIN = "http://localhost:5173"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FileDialogApi:
    """Exposed to JS as window.pywebview.api (OS-native features only)."""

    def __init__(self) -> None:
        self._window = None  # underscore: keep it out of the JS bridge

    def pick_audio_file(self) -> str | None:
        import webview
        result = self._window.create_file_dialog(
            webview.OPEN_DIALOG,
            file_types=("Audio files (*.wav;*.mp3;*.flac;*.m4a;*.aac;*.ogg;*.opus)", "All files (*.*)"),
        )
        return result[0] if result else None

    def pick_save_path(self, default_name: str) -> str | None:
        import webview
        result = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename=default_name,
                                                 file_types=("WAV (*.wav)",))
        if not result:
            return None
        return result if isinstance(result, str) else result[0]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="stemdeck")
    ap.add_argument("--dev", action="store_true", help="load UI from the Vite dev server")
    ap.add_argument("--no-window", action="store_true", help="run the server only")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token", default=None, help="fixed token (for --no-window testing)")
    args = ap.parse_args(argv)

    port = args.port or free_port()
    token = args.token or secrets.token_urlsafe(24)
    extra = (VITE_ORIGIN,) if args.dev else ()
    data = data_dir()
    configure_model_dir(data)
    app = create_app(token=token, port=port, dist_dir=None if args.dev else DIST,
                     data_dir=data, extra_origins=extra)

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, name="stemdeck-api", daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            sys.exit("API server failed to start")
        time.sleep(0.02)

    base = VITE_ORIGIN if args.dev else f"http://127.0.0.1:{port}"
    url = f"{base}/?token={token}&port={port}"
    print(f"StemDeck ready: {url}", flush=True)

    try:
        if args.no_window:
            thread.join()
        else:
            import webview
            api = FileDialogApi()
            api._window = webview.create_window("StemDeck", url, js_api=api,
                                                width=1400, height=860, min_size=(960, 600))
            icon = "stemdeck.icns" if sys.platform == "darwin" else "stemdeck.ico"
            webview.start(icon=str(ROOT / "assets" / icon))
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        app.state.hq.stop()
        app.state.worker.stop()
        thread.join(timeout=5)


def _alert_and_exit(error: BaseException) -> None:
    """The macOS app has no console: report a crash in a dialog (the trace is in the log)."""
    import subprocess
    import traceback
    traceback.print_exception(error)
    log = os.environ.get("STEMDECK_APP_LOG", "")
    message = f"StemDeck がエラーで終了しました。\n{error}\nログ: {log}"
    subprocess.run(["osascript", "-e", "on run argv", "-e",
                    'display alert "StemDeck" message (item 1 of argv) as critical', "-e", "end run",
                    message], check=False)
    sys.exit(1)


if __name__ == "__main__":
    if sys.platform == "darwin" and os.environ.get("STEMDECK_APP_LOG"):
        try:
            main()
        except SystemExit as e:
            if e.code not in (0, None):
                _alert_and_exit(e)
            raise
        except Exception as e:  # noqa: BLE001 - last resort for the bundled app
            _alert_and_exit(e)
    else:
        main()
