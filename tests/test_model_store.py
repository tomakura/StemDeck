import hashlib

import pytest
from fastapi.testclient import TestClient

from backend import model_store as M
from backend.server import create_app

PORT = 50126
BASE = f"http://127.0.0.1:{PORT}"
H = {"x-stemdeck-token": "t"}


@pytest.fixture
def fake_files(tmp_path, monkeypatch):
    """Two 'remote' files served from file:// and their local destinations."""
    src = tmp_path / "remote"
    src.mkdir()
    big, small = src / "weights.ckpt", src / "config.yaml"
    big.write_bytes(b"x" * (3 << 20))
    small.write_bytes(b"cfg: 1\n")
    dest = tmp_path / "cache"
    files = [
        M.WeightFile(big.as_uri(), dest / "weights.ckpt", sha256=hashlib.sha256(big.read_bytes()).hexdigest()),
        M.WeightFile(small.as_uri(), dest / "config.yaml",
                     sha256_prefix=hashlib.sha256(small.read_bytes()).hexdigest()[:8]),
    ]
    monkeypatch.setattr(M, "files_for", lambda model_id: files)
    monkeypatch.setattr(M.separation, "unload_model", lambda model_id: None)
    return files


def test_ensure_downloads_verifies_and_reports_progress(fake_files):
    assert M.status("htdemucs_6s") == {"downloaded": False, "bytes": 0}
    seen = []
    M.ensure("htdemucs_6s", on_progress=seen.append)
    assert all(f.dest.is_file() for f in fake_files)
    assert seen == sorted(seen) and seen[-1] == 1.0
    st = M.status("htdemucs_6s")
    assert st["downloaded"] and st["bytes"] == (3 << 20) + 7
    assert not list(fake_files[0].dest.parent.glob("*.part"))
    assert M.delete("htdemucs_6s") == (3 << 20) + 7
    assert M.status("htdemucs_6s")["downloaded"] is False


def test_checksum_mismatch_keeps_nothing(fake_files, monkeypatch):
    bad = [M.WeightFile(fake_files[0].url, fake_files[0].dest, sha256="0" * 64)]
    monkeypatch.setattr(M, "files_for", lambda model_id: bad)
    with pytest.raises(RuntimeError, match="checksum"):
        M.ensure("htdemucs_6s")
    assert not bad[0].dest.exists() and not list(bad[0].dest.parent.glob("*.part"))


def test_cancel_leaves_no_partial_file(fake_files):
    with pytest.raises(M.DownloadCancelled):
        M.ensure("htdemucs_6s", cancelled=lambda: True)
    assert not fake_files[0].dest.exists() and not list(fake_files[0].dest.parent.glob("*.part"))


def test_real_catalogue_maps_every_model_to_files():
    for mid in M.separation.MODELS:
        files = M.files_for(mid)
        assert files and all(f.dest.name for f in files)
    demucs = M.files_for("htdemucs_ft")
    assert len(demucs) == 4 and all(f.sha256_prefix and f.url.startswith("https://") for f in demucs)


def test_models_api(fake_files, tmp_path):
    app = create_app(token="t", port=PORT, dist_dir=None, data_dir=tmp_path / "data")
    with TestClient(app, base_url=BASE) as c, c.websocket_connect("/ws?token=t", headers={"origin": BASE}) as ws:
        st = c.get("/api/models/status", headers=H).json()
        assert set(st) == set(M.separation.MODELS) and st["htdemucs_6s"]["downloaded"] is False
        job = c.post("/api/models/htdemucs_6s/download", headers=H).json()["job"]
        while True:
            ev = ws.receive_json()
            if ev.get("type") == "job" and ev["id"] == job and ev["state"] in ("done", "error"):
                break
        assert ev["state"] == "done" and ev["result"]["downloaded"] is True
        assert c.get("/api/models/status", headers=H).json()["htdemucs_6s"]["downloading"] is None
        assert c.delete("/api/models/htdemucs_6s", headers=H).json()["downloaded"] is False
        assert c.post("/api/models/nope/download", headers=H).status_code == 404
    app.state.downloads.stop()
    app.state.worker.stop()
