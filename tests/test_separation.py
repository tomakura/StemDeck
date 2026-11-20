import numpy as np
import pytest
import soundfile as sf

from backend import separation as S


def test_decode_resamples_and_makes_stereo(tmp_path):
    sr = 48000
    t = np.arange(sr) / sr
    path = tmp_path / "mono48k.flac"
    sf.write(path, (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), sr)
    audio = S.decode(path)
    assert audio.dtype == np.float32 and audio.shape == (2, 44100)
    assert np.allclose(audio[0], audio[1])
    assert 0.45 < np.abs(audio).max() < 0.55


def test_decode_with_bundled_ffmpeg(tmp_path, monkeypatch):
    """Installed copies may have no ffmpeg/ffprobe on PATH: the imageio-ffmpeg
    binary must decode and still detect mono (no ffprobe to ask)."""
    import imageio_ffmpeg
    from backend import paths
    monkeypatch.setattr(paths, "ffmpeg_exe", imageio_ffmpeg.get_ffmpeg_exe)
    sr = 22050
    t = np.arange(sr) / sr
    mono = tmp_path / "mono.wav"
    sf.write(mono, (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), sr)
    a = S.decode(mono)
    assert a.shape == (2, 44100) and np.allclose(a[0], a[1]) and 0.45 < np.abs(a).max() < 0.55
    stereo = tmp_path / "stereo.wav"
    sf.write(stereo, np.stack([0.5 * np.sin(2 * np.pi * 440 * t), np.zeros_like(t)], 1).astype(np.float32), sr)
    b = S.decode(stereo)
    assert np.abs(b[1]).max() < 1e-3 and np.abs(b[0]).max() > 0.45


def test_decode_rejects_garbage(tmp_path):
    path = tmp_path / "x.mp3"
    path.write_bytes(b"definitely not audio")
    with pytest.raises(ValueError, match="decode"):
        S.decode(path)


def _cuda():
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


@pytest.mark.gpu
@pytest.mark.skipif(not _cuda(), reason="needs CUDA (and downloads model weights on first run)")
@pytest.mark.parametrize("model_id", list(S.MODELS))
def test_real_model_separates_synthetic_mix(model_id):
    names = S.MODELS[model_id]["stems"]
    sr = S.SAMPLE_RATE
    rng = np.random.default_rng(0)
    t = np.arange(int(8 * sr)) / sr
    bass = 0.3 * np.sin(2 * np.pi * 55 * t)
    keys = 0.1 * sum(np.sin(2 * np.pi * f * t) for f in (261.6, 329.6, 392.0))
    hits = np.zeros_like(t)
    for s in np.arange(0, 8, 0.5):
        i, n = int(s * sr), int(0.05 * sr)
        hits[i:i + n] += rng.standard_normal(n) * np.exp(-np.arange(n) / (0.01 * sr)) * 0.4
    mix = np.stack([bass + keys + hits] * 2).astype(np.float32)

    progress = []
    out = S.separate(mix, model_id, on_progress=progress.append)
    assert list(out) == names  # canonical names and order
    S.unload_model(model_id)
    assert all(v.shape == mix.shape and v.dtype == np.float32 for v in out.values())
    assert progress[-1] == 1.0 and all(b >= a for a, b in zip(progress, progress[1:]))
    # Demucs stems approximately sum back to the mix.
    resid = mix - sum(out.values())
    assert np.sqrt(np.mean(resid ** 2)) < 0.2 * np.sqrt(np.mean(mix ** 2))
    # Demucs puts the 55 Hz line in bass/drums. RoFormer models call pure sines
    # "other", so this routing check only applies to Demucs.
    if S.MODELS[model_id]["engine"] == "demucs":
        energy = {k: float(np.mean(v ** 2)) for k, v in out.items()}
        assert max(energy, key=energy.get) in {"bass", "drums"}


def test_cancel_raises_before_finishing():
    pytest.importorskip("torch")
    if not _cuda():
        pytest.skip("needs CUDA")
    mix = np.zeros((2, 44100 * 30), np.float32)
    with pytest.raises(S.Cancelled):
        S.separate(mix, 6, cancelled=lambda: True)


def test_resolve_model():
    assert S.resolve_model(4) == "bs_roformer_4s" and S.resolve_model("6") == "bs_roformer_sw"
    assert next(iter(S.MODELS)) == "bs_roformer_sw"  # default when settings.default_model is null
    assert S.resolve_model("bs_roformer_sw") == "bs_roformer_sw"
    for bad in (5, "nope"):
        with pytest.raises(ValueError):
            S.resolve_model(bad)


def test_canonicalize_orders_and_renames():
    x = np.zeros((2, 4), np.float32)
    out = S.canonicalize({"other": x, "Bass": x, "drums": x, "vocal": x, "piano": x, "guitar": x})
    assert list(out) == S.CANONICAL_ORDER
    with pytest.raises(RuntimeError):
        S.canonicalize({"kazoo": x})


def test_registry_is_consistent():
    for mid, m in S.MODELS.items():
        assert m["stems"] == [s for s in S.CANONICAL_ORDER if s in m["stems"]], mid
        assert m["engine"] in ("demucs", "bs_roformer")
    for mid in S.DEFAULT_FOR_COUNT.values():
        assert mid in S.MODELS
    assert set(next(iter(S.public_models().values()))) == {"label", "stems", "size_mb", "note"}