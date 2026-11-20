import json

import pytest
from fastapi.testclient import TestClient

from backend.server import create_app
from backend.settings import DEFAULTS, SettingsStore

PORT = 50125
BASE = f"http://127.0.0.1:{PORT}"
H = {"x-stemdeck-token": "t"}


def test_defaults_and_persist(tmp_path):
    s = SettingsStore(tmp_path)
    assert s.get() == DEFAULTS
    s.update({"key_sensitivity": "low", "export_bit_depth": 16})
    again = SettingsStore(tmp_path).get()
    assert again["key_sensitivity"] == "low" and again["export_bit_depth"] == 16
    assert again["hq_playback"] is True


@pytest.mark.parametrize("bad", [{"key_sensitivity": "max"}, {"export_bit_depth": 32}, {"hq_playback": "yes"},
                                 {"realtime_quality": "ultra"}, {"nope": 1}, {"default_model": 5}])
def test_rejects_bad_values(tmp_path, bad):
    with pytest.raises(ValueError):
        SettingsStore(tmp_path).update(bad)


def test_ignores_corrupt_or_stale_file(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"key_sensitivity": "bogus", "old_key": 1, "export_bit_depth": 16}))
    got = SettingsStore(tmp_path).get()
    assert got["key_sensitivity"] == "normal" and got["export_bit_depth"] == 16 and "old_key" not in got
    (tmp_path / "settings.json").write_text("{not json")
    assert SettingsStore(tmp_path).get() == DEFAULTS


def test_settings_api(tmp_path):
    app = create_app(token="t", port=PORT, dist_dir=None, data_dir=tmp_path)
    with TestClient(app, base_url=BASE) as c:
        assert c.get("/api/settings").status_code == 401
        assert c.get("/api/settings", headers=H).json()["settings"] == DEFAULTS
        r = c.patch("/api/settings", json={"realtime_quality": "high"}, headers=H)
        assert r.json()["settings"]["realtime_quality"] == "high"
        assert c.patch("/api/settings", json={"export_bit_depth": 8}, headers=H).status_code == 422
    app.state.worker.stop()
