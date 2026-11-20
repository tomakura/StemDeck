import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.server import create_app

PORT = 50123
TOKEN = "test-token"
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = BASE


@pytest.fixture
def client(tmp_path):
    app = create_app(token=TOKEN, port=PORT, dist_dir=None, data_dir=tmp_path)
    with TestClient(app, base_url=BASE) as c:
        yield c
    app.state.worker.stop()


def test_api_requires_token(client):
    assert client.get("/api/ping").status_code == 401
    assert client.get("/api/ping", headers={"x-stemdeck-token": "wrong"}).status_code == 401
    assert client.get("/api/ping", headers={"x-stemdeck-token": TOKEN}).json()["ok"] is True


def test_dev_cors_preflight_only_for_dev_origin(tmp_path):
    dev = "http://localhost:5173"
    app = create_app(token=TOKEN, port=PORT, dist_dir=None, data_dir=tmp_path, extra_origins=(dev,))
    with TestClient(app, base_url=BASE) as c:
        pre = {"access-control-request-method": "GET", "access-control-request-headers": "x-stemdeck-token"}
        ok = c.options("/api/ping", headers={"origin": dev, **pre})
        assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == dev
        bad = c.options("/api/ping", headers={"origin": "http://evil.example", **pre})
        assert "access-control-allow-origin" not in bad.headers
        # the real request still needs the token
        assert c.get("/api/ping", headers={"origin": dev}).status_code == 401
    app.state.worker.stop()


def test_foreign_host_rejected(client):
    r = client.get("/api/ping", headers={"x-stemdeck-token": TOKEN, "host": "evil.example:50123"})
    assert r.status_code == 403


def test_ws_rejects_bad_origin_or_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": "http://evil.example"}) as ws:
            ws.receive_json()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws?token=nope", headers={"origin": ORIGIN}) as ws:
            ws.receive_json()


def test_demo_job_streams_progress_and_finishes(client):
    with client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": ORIGIN}) as ws:
        job_id = client.post("/api/debug/demo-job?seconds=0.2",
                             headers={"x-stemdeck-token": TOKEN}).json()["id"]
        states = []
        while True:
            ev = ws.receive_json()
            if ev["id"] != job_id:
                continue
            states.append(ev["state"])
            if ev["state"] in ("done", "error", "cancelled"):
                break
    assert states[0] == "queued"
    assert "running" in states
    assert states[-1] == "done"
