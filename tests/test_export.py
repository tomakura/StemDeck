import numpy as np
import pytest
import soundfile as sf

from backend import export
from backend.project import default_mixer

from test_api_projects import BASE, H, TOKEN, make_client, wait_for_project, wav_bytes

SR = 44100


def tone(freq, seconds=2.0, amp=0.2):
    t = np.arange(int(seconds * SR)) / SR
    x = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    return np.stack([x, x])


def project(stems, **kw):
    p = {"mixer": default_mixer(list(stems)), "key": 0, "tempo": 1.0}
    p.update(kw)
    return p


def test_audible_stems_follow_mute_solo_and_gain():
    m = default_mixer(["drums", "bass", "vocals"])
    assert set(export.audible_stems(m)) == {"drums", "bass", "vocals"}
    m["stems"]["bass"]["mute"] = True
    m["stems"]["vocals"]["gain_db"] = -6.0
    heard = export.audible_stems(m)
    assert set(heard) == {"drums", "vocals"} and heard["vocals"] == pytest.approx(0.501, abs=1e-3)
    m["stems"]["drums"]["solo"] = True
    assert set(export.audible_stems(m)) == {"drums"}
    m["stems"]["drums"]["gain_db"] = -60.0  # fader at the bottom = silent
    assert export.audible_stems(m) == {}


def test_unchanged_mix_is_the_sum_of_stems():
    stems = {"drums": tone(110), "vocals": tone(440)}
    out = export.mixdown(stems, SR, project(stems))
    assert out.shape == (2, 2 * SR)
    np.testing.assert_allclose(out, stems["drums"] + stems["vocals"], atol=1e-6)


def dominant_freq(x):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / SR)[np.argmax(spec)]


def test_key_follow_and_tempo():
    stems = {"drums": tone(200), "vocals": tone(440)}
    p = project(stems, key=12, tempo=1.25)  # drums don't follow key by default
    p["mixer"]["stems"]["vocals"]["mute"] = True
    drums_only = export.mixdown(stems, SR, p)
    assert drums_only.shape[1] == round(2 * SR / 1.25)
    assert dominant_freq(drums_only[0, 4000:-4000]) == pytest.approx(200, rel=0.02)

    p["mixer"]["stems"]["vocals"]["mute"] = False
    p["mixer"]["stems"]["drums"]["mute"] = True
    vocals_only = export.mixdown(stems, SR, p)
    assert dominant_freq(vocals_only[0, 4000:-4000]) == pytest.approx(880, rel=0.02)


def test_master_gain_and_cancel():
    stems = {"bass": tone(110)}
    p = project(stems)
    p["mixer"]["master_db"] = -6.0
    out = export.mixdown(stems, SR, p)
    assert np.max(np.abs(out)) == pytest.approx(0.2 * 0.501, rel=0.01)
    assert export.mixdown(stems, SR, p, cancelled=lambda: True) is None


def test_write_wav_reports_peak_and_clips(tmp_path):
    audio = np.stack([np.linspace(-1.5, 1.5, 1000, dtype=np.float32)] * 2)
    path = tmp_path / "mix.wav"
    peak = export.write_wav(path, audio, SR)
    assert peak == pytest.approx(20 * np.log10(1.5), abs=0.01)
    data, sr = sf.read(path, always_2d=True)
    assert sr == SR and data.shape == (1000, 2) and np.max(np.abs(data)) <= 1.0
    assert sf.info(path).subtype == "PCM_24"
    assert not list(tmp_path.glob(".*partial*"))


def test_prevent_clipping_only_turns_down_loud_mixes():
    loud = np.stack([np.linspace(-1.4, 1.4, 1000, dtype=np.float32)] * 2)
    out, gain = export.prevent_clipping(loud)
    assert export.peak_db(out) == pytest.approx(-1.0, abs=0.01) and gain < 0
    quiet = loud * 0.5
    out, gain = export.prevent_clipping(quiet)
    assert gain == 0.0 and out is quiet


def test_write_wav_16_bit(tmp_path):
    path = tmp_path / "m.wav"
    export.write_wav(path, np.zeros((2, 100), np.float32), SR, bit_depth=16)
    assert sf.info(path).subtype == "PCM_16"


def test_validate_target(tmp_path):
    assert export.validate_target(str(tmp_path / "a.WAV")).name == "a.WAV"
    assert export.validate_target(str(tmp_path / "a.mp3")).suffix == ".wav"
    with pytest.raises(ValueError):
        export.validate_target("relative.wav")
    with pytest.raises(ValueError):
        export.validate_target(str(tmp_path / "missing" / "a.wav"))


def test_export_api_writes_the_current_mix(tmp_path):
    app, client = make_client(tmp_path)
    with client, client.websocket_connect(f"/ws?token={TOKEN}", headers={"origin": BASE}) as ws:
        pid = client.post("/api/projects/upload?filename=s.wav&stems=4", content=wav_bytes(), headers=H).json()["project"]["id"]
        assert wait_for_project(ws, pid)[0]["status"] == "ready"
        client.patch(f"/api/projects/{pid}", json={"tempo": 1.5, "key": 3}, headers=H)
        target = tmp_path / "out.wav"
        r = client.post(f"/api/projects/{pid}/export", json={"path": str(target)}, headers=H)
        assert r.status_code == 200, r.text
        job = r.json()["job"]
        while True:
            ev = ws.receive_json()
            if ev.get("type") == "job" and ev["id"] == job and ev["state"] in ("done", "error"):
                break
        assert ev["state"] == "done", ev
        assert ev["result"]["path"] == str(target)
        info = sf.info(target)
        assert info.samplerate == 44100 and info.frames == round(int(1.5 * 44100) / 1.5)
        assert info.subtype == "PCM_24" and ev["result"]["peak_db"] <= -0.99  # normalize is on by default

        client.patch("/api/settings", json={"export_bit_depth": 16, "export_normalize": False}, headers=H)
        job = client.post(f"/api/projects/{pid}/export", json={"path": str(target)}, headers=H).json()["job"]
        while True:
            ev = ws.receive_json()
            if ev.get("type") == "job" and ev["id"] == job and ev["state"] in ("done", "error"):
                break
        assert sf.info(target).subtype == "PCM_16" and ev["result"]["gain_db"] == 0.0
        assert client.post(f"/api/projects/{pid}/export", json={"path": "rel.wav"}, headers=H).status_code == 422
    app.state.worker.stop()
