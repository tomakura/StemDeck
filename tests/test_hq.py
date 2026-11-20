import io

import numpy as np
import soundfile as sf

from backend import render
from backend.hq import HEADROOM

from test_api_projects import BASE, H, TOKEN, make_client, wait_for_project, wav_bytes


def hq_events(ws, version, until_job):
    events = []
    while True:
        ev = ws.receive_json()
        if ev.get("type") == "hq" and ev["version"] == version:
            events.append(ev)
        if ev.get("type") == "job" and ev["id"] == until_job and ev["state"] in ("done", "cancelled", "error"):
            return events, ev


def test_hq_renders_only_processed_stems_and_serves_chunks(tmp_path):
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        pid = client.post("/api/projects/upload?filename=s.wav&stems=4", content=wav_bytes(seconds=10), headers=H).json()["project"]["id"]
        assert wait_for_project(ws, pid)[0]["status"] == "ready"
        semis = {"drums": 0, "bass": 3, "other": 3, "vocals": 3}
        job = client.post(f"/api/projects/{pid}/hq", json={"version": 1, "tempo": 1.0, "semis": semis, "position": 9.0},
                          headers=H).json()["job"]
        events, end = hq_events(ws, 1, job)
        assert end["state"] == "done"
        assert {e["stem"] for e in events} == {"bass", "other", "vocals"}  # drums untouched at tempo 1
        # nearest-first: the chunk under the playhead (8-10 s -> index 1) comes first
        assert events[0]["index"] == 1
        assert events[-1]["progress"] == 1.0

        ev = events[0]
        chunk = client.get(ev["url"], headers=H)
        assert chunk.status_code == 200 and chunk.headers["content-type"] == "audio/flac"
        data, sr = sf.read(io.BytesIO(chunk.content), always_2d=True)
        assert sr == 44100 and data.shape[0] == ev["out_len"]

        # chunks match a direct render (after undoing the stored headroom)
        stems, _ = app.state.store.load_stems(pid)
        plans = render.plan_chunks(stems["bass"].shape[1], sr, 1.0)
        want = render.render_chunk(stems["bass"], sr, plans[1], 3, 1.0, first=False, last=True)
        got = next(e for e in events if e["stem"] == "bass" and e["index"] == 1)
        got_data, _ = sf.read(io.BytesIO(client.get(got["url"], headers=H).content), always_2d=True)
        np.testing.assert_allclose(got_data.T / HEADROOM, want, atol=2e-4)

        # tempo change: drums need rendering too
        job2 = client.post(f"/api/projects/{pid}/hq", json={"version": 2, "tempo": 1.25, "semis": semis}, headers=H).json()["job"]
        events2, _ = hq_events(ws, 2, job2)
        assert "drums" in {e["stem"] for e in events2}

        assert client.get(f"/api/projects/{pid}/hq/nothere/0", headers=H).status_code == 404
        assert client.get(f"/api/projects/{pid}/hq/../0", headers=H).status_code == 404
        assert client.post(f"/api/projects/{pid}/hq", json={"version": 3, "tempo": 1.0, "semis": {"kazoo": 1}},
                           headers=H).status_code == 422
    app.state.hq.stop()
    app.state.worker.stop()


def test_new_request_cancels_the_old_one(tmp_path):
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        pid = client.post("/api/projects/upload?filename=s.wav&stems=4", content=wav_bytes(seconds=40), headers=H).json()["project"]["id"]
        assert wait_for_project(ws, pid)[0]["status"] == "ready"
        semis = {"drums": 2, "bass": 2, "other": 2, "vocals": 2}
        j1 = client.post(f"/api/projects/{pid}/hq", json={"version": 1, "tempo": 1.0, "semis": semis}, headers=H).json()["job"]
        j2 = client.post(f"/api/projects/{pid}/hq", json={"version": 2, "tempo": 1.0, "semis": {k: 5 for k in semis}},
                         headers=H).json()["job"]
        states = {}
        while len(states) < 2:
            ev = ws.receive_json()
            if ev.get("type") == "job" and ev["id"] in (j1, j2) and ev["state"] in ("done", "cancelled", "error"):
                states[ev["id"]] = ev["state"]
        assert states == {j1: "cancelled", j2: "done"}
    app.state.hq.stop()
    app.state.worker.stop()
