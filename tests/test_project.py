import numpy as np
import pytest
import soundfile as sf

from backend.project import SAMPLES_PER_PEAK, ProjectNotFound, ProjectStore, compute_peaks

SR = 44100


@pytest.fixture
def store(tmp_path):
    return ProjectStore(tmp_path)


@pytest.fixture
def source(tmp_path):
    p = tmp_path / "My Song.MP3"
    p.write_bytes(b"fake audio bytes")
    return p


def stems(n=SR * 2):
    t = np.arange(n) / SR
    s = np.stack([np.sin(2 * np.pi * 220 * t), np.sin(2 * np.pi * 330 * t)]).astype(np.float32) * 0.5
    return {"vocals": s, "drums": s * 0.5, "bass": s * 0.25, "other": s * 0.1}


def test_create_copies_source_and_starts_separating(store, source):
    p = store.create(source, 4, "htdemucs_ft")
    assert p["status"] == "separating" and p["name"] == "My Song"
    assert (store.dir(p["id"]) / "source.mp3").read_bytes() == b"fake audio bytes"
    assert store.get(p["id"]) == p


def test_save_stems_writes_flac_peaks_and_defaults(store, source):
    pid = store.create(source, 4, "htdemucs_ft")["id"]
    data = stems()
    p = store.save_stems(pid, data, SR)
    assert p["status"] == "ready" and p["length"] == SR * 2 and p["sample_rate"] == SR
    assert p["stems"] == ["vocals", "drums", "bass", "other"]
    assert p["mixer"]["stems"]["drums"]["key_follow"] is False
    assert p["mixer"]["stems"]["vocals"]["key_follow"] is True
    assert p["loop"] == {"enabled": False, "start": 0, "end": SR * 2}
    back, sr = sf.read(store.stem_path(pid, "vocals"), dtype="float32", always_2d=True)
    assert sr == SR and np.abs(back.T - data["vocals"]).max() < 1e-4  # 24-bit
    import json
    peaks = json.loads(store.peaks_path(pid).read_text())
    assert peaks["samples_per_peak"] == SAMPLES_PER_PEAK
    assert len(peaks["stems"]["vocals"]) == 2 * int(np.ceil(SR * 2 / SAMPLES_PER_PEAK))


def test_compute_peaks_min_max():
    a = np.zeros((2, 1000), np.float32)
    a[:, 10] = 0.8
    a[:, 500] = -0.6
    p = compute_peaks(a, samples_per_peak=100)
    assert len(p) == 20
    assert p[1] == pytest.approx(0.8) and p[10] == pytest.approx(-0.6)


def test_update_validates(store, source):
    pid = store.create(source, 4, "htdemucs_ft")["id"]
    store.save_stems(pid, stems(), SR)
    p = store.update(pid, {"key": -3, "tempo": 0.9, "loop": {"enabled": True, "start": 100},
                           "mixer": {"stems": {"vocals": {"mute": True, "gain_db": -6}}, "master_db": -1}})
    assert p["key"] == -3 and p["tempo"] == 0.9
    assert p["loop"] == {"enabled": True, "start": 100, "end": SR * 2}
    assert p["mixer"]["stems"]["vocals"] == {"gain_db": -6, "mute": True, "solo": False, "key_follow": True}
    assert p["mixer"]["master_db"] == -1
    for bad in ({"status": "ready"}, {"key": 13}, {"tempo": 2.0}, {"mixer": {"stems": {"piano": {}}}}):
        with pytest.raises(ValueError):
            store.update(pid, bad)


def test_list_newest_first_and_delete(store, source):
    a = store.create(source, 4, "htdemucs_ft")["id"]
    b = store.create(source, 6, "htdemucs_6s")["id"]
    store.update(a, {"name": "renamed"})
    assert [p["id"] for p in store.list()] == [a, b]
    store.delete(a)
    assert [p["id"] for p in store.list()] == [b]
    with pytest.raises(ProjectNotFound):
        store.get(a)


@pytest.mark.parametrize("pid", ["..", "../x", "a/b", "a\\b", ""])
def test_ids_cannot_escape(store, pid):
    with pytest.raises(ProjectNotFound):
        store.get(pid)
