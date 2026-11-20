"""Project API with a fake separator (no GPU). Decoding uses the real ffmpeg path."""
import io
import threading

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backend import separation
from backend.server import create_app

PORT = 50124
TOKEN = "t"
BASE = f"http://127.0.0.1:{PORT}"
H = {"x-stemdeck-token": TOKEN}


def fake_separator(audio, stem_count, *, on_progress, cancelled):
    names = ["drums", "bass", "other", "vocals"] + (["guitar", "piano"] if stem_count == 6 else [])
    for i in range(4):
        if cancelled():
            raise separation.Cancelled()
        on_progress((i + 1) / 4)
    return {n: audio * (k + 1) / 10 for k, n in enumerate(names)}


def wav_bytes(seconds=1.5, sr=48000, channels=1):
    t = np.arange(int(seconds * sr)) / sr
    x = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    data = np.stack([x] * channels, axis=1)
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def make_client(tmp_path, separator=fake_separator):
    app = create_app(token=TOKEN, port=PORT, dist_dir=None, data_dir=tmp_path / "data", separator=separator)
    return app, TestClient(app, base_url=BASE)


def wait_for_project(ws, pid):
    events = []
    while True:
        ev = ws.receive_json()
        events.append(ev)
        if ev.get("type") == "project" and ev["id"] == pid and ev["status"] != "separating":
            return ev, events


def test_upload_separates_and_serves_stems(tmp_path):
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        r = client.post("/api/projects/upload?filename=song.wav&stems=4", content=wav_bytes(), headers=H)
        assert r.status_code == 200, r.text
        pid = r.json()["project"]["id"]
        final, events = wait_for_project(ws, pid)
        assert final["status"] == "ready"
        progress = [e["progress"] for e in events if e.get("type") == "job" and e.get("state") == "running"]
        assert progress == [0.25, 0.5, 0.75, 1.0]

        p = client.get(f"/api/projects/{pid}", headers=H).json()
        assert p["stems"] == ["drums", "bass", "other", "vocals"]
        assert p["sample_rate"] == 44100 and p["length"] == int(1.5 * 44100)  # resampled 48k -> 44.1k

        stem = client.get(f"/api/projects/{pid}/stems/vocals", headers=H)
        assert stem.headers["content-type"] == "audio/flac"
        data, sr = sf.read(io.BytesIO(stem.content), always_2d=True)
        assert sr == 44100 and data.shape == (int(1.5 * 44100), 2)  # mono input -> stereo

        peaks = client.get(f"/api/projects/{pid}/peaks", headers=H).json()
        assert set(peaks["stems"]) == set(p["stems"])

        assert client.get("/api/projects", headers=H).json()[0]["id"] == pid
        assert client.patch(f"/api/projects/{pid}", json={"key": 2}, headers=H).json()["key"] == 2
        assert client.patch(f"/api/projects/{pid}", json={"key": 99}, headers=H).status_code == 422
        assert client.get(f"/api/projects/{pid}/stems/piano", headers=H).status_code == 404
        assert client.delete(f"/api/projects/{pid}", headers=H).json() == {"ok": True}
        assert client.get(f"/api/projects/{pid}", headers=H).status_code == 404
    app.state.worker.stop()


def test_create_from_path_and_six_stems(tmp_path):
    src = tmp_path / "in.wav"
    src.write_bytes(wav_bytes(channels=2, sr=44100))
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        r = client.post("/api/projects", json={"path": str(src), "stems": 6}, headers=H)
        pid = r.json()["project"]["id"]
        assert r.json()["project"]["model"] == "htdemucs_6s"
        assert wait_for_project(ws, pid)[0]["status"] == "ready"
        assert len(client.get(f"/api/projects/{pid}", headers=H).json()["stems"]) == 6
        assert client.post("/api/projects", json={"path": str(src), "stems": 5}, headers=H).status_code == 422
        assert client.post("/api/projects", json={"path": str(tmp_path / "nope.wav")}, headers=H).status_code == 422
    app.state.worker.stop()


def test_undecodable_file_marks_project_error(tmp_path):
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        pid = client.post("/api/projects/upload?filename=x.mp3", content=b"not audio", headers=H).json()["project"]["id"]
        final, _ = wait_for_project(ws, pid)
        assert final["status"] == "error" and "decode" in final["error"]
        assert client.get(f"/api/projects/{pid}", headers=H).json()["status"] == "error"
    app.state.worker.stop()


def test_cancel_marks_project_cancelled(tmp_path):
    started, release = threading.Event(), threading.Event()

    def slow_separator(audio, stem_count, *, on_progress, cancelled):
        started.set()
        release.wait(5)
        return fake_separator(audio, stem_count, on_progress=on_progress, cancelled=cancelled)

    app, client = make_client(tmp_path, slow_separator)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        r = client.post("/api/projects/upload?filename=a.wav", content=wav_bytes(), headers=H).json()
        assert started.wait(5)
        assert client.post(f"/api/jobs/{r['job']}/cancel", headers=H).json() == {"ok": True}
        release.set()
        final, _ = wait_for_project(ws, r["project"]["id"])
        assert final["status"] == "cancelled"
    app.state.worker.stop()


def test_project_api_requires_token(tmp_path):
    app, client = make_client(tmp_path)
    with client:
        assert client.get("/api/projects").status_code == 401
    app.state.worker.stop()
