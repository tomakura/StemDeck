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
@pytest.mark.parametrize("stem_count,names", [
    (4, {"drums", "bass", "other", "vocals"}),
    (6, {"drums", "bass", "other", "vocals", "guitar", "piano"}),
])
def test_real_model_separates_synthetic_mix(stem_count, names):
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
    out = S.separate(mix, stem_count, on_progress=progress.append)
    assert set(out) == names
    assert all(v.shape == mix.shape and v.dtype == np.float32 for v in out.values())
    assert progress[-1] == 1.0 and all(b >= a for a, b in zip(progress, progress[1:]))
    # Demucs stems approximately sum back to the mix.
    resid = mix - sum(out.values())
    assert np.sqrt(np.mean(resid ** 2)) < 0.2 * np.sqrt(np.mean(mix ** 2))
    # The bass line should land mostly in "bass".
    energy = {k: float(np.mean(v ** 2)) for k, v in out.items()}
    assert max(energy, key=energy.get) in {"bass", "drums"}


def test_cancel_raises_before_finishing():
    pytest.importorskip("torch")
    if not _cuda():
        pytest.skip("needs CUDA")
    mix = np.zeros((2, 44100 * 30), np.float32)
    with pytest.raises(S.Cancelled):
        S.separate(mix, 6, cancelled=lambda: True)
