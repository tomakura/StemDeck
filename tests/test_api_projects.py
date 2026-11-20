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


def fake_separator(audio, model_id, *, on_progress, cancelled):
    names = separation.MODELS[model_id]["stems"]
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


def fake_analyzer(stems, sr):
    return {"version": 1, "bpm": 120.0, "beats": [0.5, 1.0, 1.5, 2.0], "beats_per_bar": 4,
            "downbeat_offset": 0, "beat_confidence": 1.0, "downbeat_confidence": 1.0,
            "key_segments": [{"start_bar": 0, "end_bar": 1, "key": "A minor", "confidence": 0.9}],
            "global_key": {"key": "A minor", "confidence": 0.9}}


def make_client(tmp_path, separator=fake_separator, analyzer=fake_analyzer):
    app = create_app(token=TOKEN, port=PORT, dist_dir=None, data_dir=tmp_path / "data",
                     separator=separator, analyzer=analyzer)
    return app, TestClient(app, base_url=BASE)


def wait_for_project(ws, pid):
    events = []
    while True:
        ev = ws.receive_json()
        events.append(ev)
        if ev.get("type") == "project" and ev["id"] == pid and ev["status"] != "separating":
            return ev, events


def test_reseparate_swaps_stems_and_keeps_user_settings(tmp_path):
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        pid = client.post("/api/projects/upload?filename=s.wav&stems=4", content=wav_bytes(), headers=H).json()["project"]["id"]
        assert wait_for_project(ws, pid)[0]["status"] == "ready"
        n = client.get(f"/api/projects/{pid}", headers=H).json()["length"]
        client.patch(f"/api/projects/{pid}", json={
            "key": 3, "tempo": 1.2, "loop": {"enabled": True, "start": 100, "end": n // 2},
            "mixer": {"stems": {"vocals": {"gain_db": -4.0, "mute": True}}, "master_db": -2.0}}, headers=H)
        client.patch(f"/api/projects/{pid}/analysis/overrides", json={"downbeat_offset": 2}, headers=H)
        before = client.get(f"/api/projects/{pid}", headers=H).json()

        r = client.post(f"/api/projects/{pid}/separate", json={"model": "htdemucs_6s"}, headers=H)
        assert r.status_code == 200, r.text
        events = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "project" and ev["id"] == pid and "reseparated" in ev:
                break
        assert ev["reseparated"] is True
        p = client.get(f"/api/projects/{pid}", headers=H).json()
        assert p["model"] == "htdemucs_6s" and p["stem_count"] == 6 and len(p["stems"]) == 6
        assert p["key"] == 3 and p["tempo"] == 1.2 and p["loop"] == before["loop"]
        assert p["mixer"]["stems"]["vocals"] == {**before["mixer"]["stems"]["vocals"]}
        assert p["mixer"]["stems"]["piano"]["gain_db"] == 0.0 and p["mixer"]["master_db"] == -2.0
        assert p["source_version"] == before["source_version"] + 1 and not p.get("reseparating")
        assert client.get(f"/api/projects/{pid}/stems/piano", headers=H).status_code == 200
        assert len(client.get(f"/api/projects/{pid}/peaks", headers=H).json()["stems"]) == 6
        assert client.get(f"/api/projects/{pid}/analysis", headers=H).json()["overrides"] == {"downbeat_offset": 2}
        d = app.state.store.dir(pid)
        assert not (d / "stems.new").exists() and not (d / "stems.old").exists()

        assert client.post(f"/api/projects/{pid}/separate", json={"model": "nope"}, headers=H).status_code == 422
    app.state.worker.stop()


def test_failed_reseparation_keeps_old_stems(tmp_path):
    calls = {"n": 0}

    def flaky(audio, model, *, on_progress, cancelled):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("GPU fell over")
        return fake_separator(audio, model, on_progress=on_progress, cancelled=cancelled)

    app, client = make_client(tmp_path, separator=flaky)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        pid = client.post("/api/projects/upload?filename=s.wav&stems=4", content=wav_bytes(), headers=H).json()["project"]["id"]
        assert wait_for_project(ws, pid)[0]["status"] == "ready"
        client.post(f"/api/projects/{pid}/separate", json={"stems": 6}, headers=H)
        while True:
            ev = ws.receive_json()
            if ev.get("type") == "project" and "reseparated" in ev:
                break
        assert ev["reseparated"] is False and "GPU" in ev["error"]
        p = client.get(f"/api/projects/{pid}", headers=H).json()
        assert len(p["stems"]) == 4 and p["status"] == "ready" and not p.get("reseparating")
        assert client.get(f"/api/projects/{pid}/stems/vocals", headers=H).status_code == 200
    app.state.worker.stop()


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
        assert p["stems"] == ["vocals", "drums", "bass", "other"]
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
        assert r.json()["project"]["model"] == "bs_roformer_sw"  # default for 6 stems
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

    def slow_separator(audio, model_id, *, on_progress, cancelled):
        started.set()
        release.wait(5)
        return fake_separator(audio, model_id, on_progress=on_progress, cancelled=cancelled)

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


def wait_for_analysis(ws, pid):
    while True:
        ev = ws.receive_json()
        if ev.get("type") == "analysis" and ev["id"] == pid and ev["status"] in ("ready", "error"):
            return ev


def test_analysis_runs_after_separation_with_real_analyzer(tmp_path):
    """Separator returns a synthetic song (120 BPM, A minor -> C minor); the real
    analyzer runs automatically, then overrides and re-analysis via the API."""
    from tests.test_analysis import A_MINOR, C_MINOR, song

    stems, _, _ = song(A_MINOR * 2 + C_MINOR * 2, bpm=120, pickup=1)

    def song_separator(audio, model_id, *, on_progress, cancelled):
        on_progress(1.0)
        return stems

    from backend import analysis
    app, client = make_client(tmp_path, song_separator, analyzer=analysis.analyze)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        pid = client.post("/api/projects/upload?filename=s.wav", content=wav_bytes(), headers=H).json()["project"]["id"]
        assert client.post(f"/api/projects/{pid}/analysis", headers=H).status_code == 409  # still separating
        assert wait_for_analysis(ws, pid)["status"] == "ready"

        view = client.get(f"/api/projects/{pid}/analysis", headers=H).json()
        assert view["status"] == "ready" and view["overrides"] == {}
        auto = view["auto"]
        assert abs(auto["bpm"] - 120) <= 1
        assert [s["key"] for s in auto["key_segments"]] == ["A minor", "C minor"]
        assert view["effective"] == auto

        r = client.patch(f"/api/projects/{pid}/analysis/overrides", headers=H,
                         json={"bpm": auto["bpm"] * 2, "global_key": "C minor"})
        assert r.status_code == 200, r.text
        v = r.json()
        assert v["overrides"]["global_key"] == "C minor"
        assert len(v["effective"]["beats"]) == 2 * len(auto["beats"]) - 1
        assert v["auto"] == auto  # automatic result untouched
        assert client.patch(f"/api/projects/{pid}/analysis/overrides", headers=H,
                            json={"downbeat_offset": 9}).status_code == 422

        # re-analysis replaces auto but keeps the user's corrections
        assert client.post(f"/api/projects/{pid}/analysis", headers=H).status_code == 200
        assert wait_for_analysis(ws, pid)["status"] == "ready"
        v = client.get(f"/api/projects/{pid}/analysis", headers=H).json()
        assert v["overrides"]["global_key"] == "C minor" and v["effective"]["global_key"]["key"] == "C minor"

        # clearing an override falls back to the automatic value
        v = client.patch(f"/api/projects/{pid}/analysis/overrides", headers=H, json={"global_key": None, "bpm": None}).json()
        assert v["overrides"] == {} and v["effective"]["global_key"]["key"] == auto["global_key"]["key"]
    app.state.worker.stop()

def test_models_endpoint_and_create_by_model_id(tmp_path):
    src = tmp_path / "in.wav"
    src.write_bytes(wav_bytes(channels=2, sr=44100))
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        models = client.get("/api/separation/models", headers=H).json()
        assert {"htdemucs_ft", "htdemucs_6s", "bs_roformer_sw"} <= set(models)
        for m in models.values():
            assert set(m) == {"label", "stems", "size_mb", "note"}
        assert models["bs_roformer_sw"]["stems"] == ["vocals", "drums", "bass", "guitar", "piano", "other"]

        r = client.post("/api/projects", json={"path": str(src), "model": "bs_roformer_sw"}, headers=H)
        assert r.status_code == 200, r.text
        pid = r.json()["project"]["id"]
        assert r.json()["project"]["model"] == "bs_roformer_sw" and r.json()["project"]["stem_count"] == 6
        assert wait_for_project(ws, pid)[0]["status"] == "ready"
        assert client.get(f"/api/projects/{pid}", headers=H).json()["stems"] == models["bs_roformer_sw"]["stems"]

        r = client.post("/api/projects/upload?filename=a.wav&model=htdemucs_6s", content=wav_bytes(), headers=H)
        assert r.json()["project"]["model"] == "htdemucs_6s"
        assert client.post("/api/projects", json={"path": str(src), "model": "nope"}, headers=H).status_code == 422
    app.state.worker.stop()