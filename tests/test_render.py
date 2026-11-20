import numpy as np
import pytest
import soundfile as sf

from backend import render as R

SR = 44100


def make_signal(seconds=20.0, seed=0):
    """Harmonic tones + gliding tone + percussive clicks; stereo."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    x = 0.2 * np.sin(2 * np.pi * 220 * t) + 0.1 * np.sin(2 * np.pi * 330 * t)
    x += 0.1 * np.sin(2 * np.pi * (440 + 60 * np.sin(2 * np.pi * 0.25 * t)) * t)
    hits = np.zeros_like(t)
    for start in np.arange(0.1, seconds, 0.5):
        i = int(start * SR)
        n = int(0.05 * SR)
        hits[i:i + n] += rng.standard_normal(n) * np.exp(-np.arange(n) / (0.01 * SR)) * 0.3
    left = x + hits
    right = 0.9 * x + hits
    return np.stack([left, right]).astype(np.float32)


SETTINGS = R.RenderSettings(chunk_seconds=4.0, pad_seconds=0.5, xfade_seconds=0.03)
CASES = [(0.0, 1.0), (3.0, 1.0), (-5.0, 1.0), (0.0, 0.8), (2.0, 1.25)]


def render_chunked(audio, semis, tempo, settings=SETTINGS):
    plans = R.plan_chunks(audio.shape[1], SR, tempo, settings)
    chunks = [(p, R.render_chunk(audio, SR, p, semis, tempo, settings,
                                 first=p.index == 0, last=p.index == len(plans) - 1)) for p in plans]
    return plans, R.assemble(chunks, audio.shape[0], R.out_length(audio.shape[1], tempo))


def rms_db(x, win):
    n = x.shape[-1] // win
    frames = x[..., : n * win].reshape(x.shape[0], n, win)
    return 10 * np.log10(np.mean(frames ** 2, axis=(0, 2)) + 1e-12)


@pytest.fixture(scope="module")
def audio():
    return make_signal()


def test_plan_covers_output_contiguously():
    plans = R.plan_chunks(int(10.3 * SR), SR, 1.25, SETTINGS)
    X = int(SETTINGS.xfade_seconds * SR)
    for a, b in zip(plans, plans[1:]):
        assert a.src_end == b.src_start
        assert a.out_start + a.out_len == b.out_start + X  # tail overlaps next head by X
    assert plans[-1].out_start + plans[-1].out_len == R.out_length(int(10.3 * SR), 1.25)


@pytest.mark.parametrize("semis,tempo", CASES)
def test_chunked_matches_full_render(audio, semis, tempo):
    full = R.stretch_aligned(audio, SR, semis, tempo, SETTINGS)
    plans, chunked = render_chunked(audio, semis, tempo)
    n = min(full.shape[1], chunked.shape[1])
    assert abs(full.shape[1] - chunked.shape[1]) <= 2
    full, chunked = full[:, :n], chunked[:, :n]

    # Loudness: 200 ms RMS stays within 1.5 dB of the full render (ignoring song edges).
    win = int(0.2 * SR)
    d = np.abs(rms_db(chunked, win) - rms_db(full, win))[1:-1]
    assert d.max() < 1.5, d.max()

    # No clicks: the sample-step at chunk joins is no bigger than the full render's typical max.
    X = int(SETTINGS.xfade_seconds * SR)
    step_full = np.abs(np.diff(full, axis=1)).max()
    for p in plans[1:]:
        lo, hi = max(1, p.out_start - 64), min(n - 1, p.out_start + X + 64)
        step = np.abs(np.diff(chunked[:, lo:hi], axis=1)).max()
        assert step <= step_full * 1.05, (p.index, step, step_full)


def click_track(seconds, seed=1):
    """Random-spaced noise bursts: unambiguous for timing (no periodicity)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    x = np.zeros(n, np.float32)
    pos = np.cumsum(rng.uniform(0.15, 0.4, int(seconds * 5)) * SR).astype(int)
    pos = pos[pos < n - SR]
    m = int(0.02 * SR)
    for p in pos:
        x[p:p + m] += rng.standard_normal(m) * np.exp(-np.arange(m) / (0.003 * SR)) * 0.5
    return np.stack([x, x]), pos


def onset_lag(ideal_env, y_env, s, e, maxlag=3000):
    c = np.correlate(y_env[s - maxlag:e + maxlag], ideal_env[s:e], "valid")
    return int(np.argmax(c)) - maxlag


@pytest.mark.parametrize("semis,tempo", CASES + [(-3.0, 1.5), (5.0, 0.7)])
@pytest.mark.parametrize("chunked", [False, True])
def test_no_timing_drift(semis, tempo, chunked):
    """Pitched stems must stay locked to unpitched ones (drums) over the song.
    Guards against the R3 drift found in the spike."""
    audio, pos = click_track(40)
    y = render_chunked(audio, semis, tempo)[1] if chunked else R.stretch(audio, SR, semis, tempo, SETTINGS)
    env = lambda v: np.convolve(np.abs(v), np.ones(1024) / 1024, "same")
    ideal = np.zeros(y.shape[1] + SR, np.float32)
    m = int(0.02 * SR)
    for p in pos:
        q = int(round(p / tempo))
        ideal[q:q + m] += np.exp(-np.arange(m) / (0.003 * SR))
    I, Y = env(ideal), env(y[0])
    lags = []
    for t0 in (3, 13, 23, 32):
        s = int(t0 * SR / tempo)
        lags.append(onset_lag(I, Y, s, s + 4 * SR))
    # Constant latency is fine; growth over ~30 s of song is not (~1 ms tolerance).
    # R3 drifts by >1000 samples here; R2 stays within ~10.
    assert max(lags) - min(lags) <= 40, lags


@pytest.mark.parametrize("semis,tempo", CASES + [(-12.0, 1.0), (5.0, 0.7)])
@pytest.mark.parametrize("chunked", [False, True])
def test_constant_offset_is_removed(semis, tempo, chunked):
    """After alignment, pitched/stretched output lines up with the ideal timeline
    (and therefore with drums and the realtime path) to within ~1 ms."""
    audio, pos = click_track(12, seed=5)
    y = render_chunked(audio, semis, tempo)[1] if chunked else R.stretch_aligned(audio, SR, semis, tempo, SETTINGS)
    env = lambda v: np.convolve(np.abs(v), np.ones(1024) / 1024, "same")
    ideal = np.zeros(y.shape[1] + SR, np.float32)
    m = int(0.02 * SR)
    for p in pos:
        q = int(round(p / tempo))
        ideal[q:q + m] += np.exp(-np.arange(m) / (0.003 * SR))
    s = int(2 * SR / tempo)
    lag = onset_lag(env(ideal), env(y[0]), s, s + int(6 * SR / tempo))
    assert abs(lag) <= 45, lag


def test_order_nearest_first():
    plans = R.plan_chunks(10 * SR, SR, 1.0, R.RenderSettings(chunk_seconds=2))
    order = [p.index for p in R.order_from(plans, int(4.5 * SR))]
    assert order == [2, 3, 4, 1, 0]


def test_cancel_stops_within_one_chunk(audio, tmp_path):
    rendered = []
    ok = R.render_stem_chunks(audio, SR, 2.0, 1.0, tmp_path, settings=SETTINGS,
                              cancelled=lambda: len(rendered) >= 2,
                              on_chunk=lambda p, f: rendered.append(p.index))
    assert ok is False
    assert len(rendered) == 2
    assert len(list(tmp_path.glob("chunk_*.wav"))) == 2


def test_atomic_write_leaves_no_temp_and_is_readable(tmp_path):
    data = make_signal(1.0)
    path = tmp_path / "x" / "chunk_0000.wav"
    R.write_atomic(path, data, SR)
    back, sr = sf.read(path, dtype="float32", always_2d=True)
    assert sr == SR and back.T.shape == data.shape
    assert [p.name for p in path.parent.iterdir()] == ["chunk_0000.wav"]


def test_cache_key_changes_with_every_input():
    base = dict(project_id="p", stem="vocals", source_version="1", semitones=2.0, tempo=1.0,
                settings=R.RenderSettings())
    k = R.cache_key(**base)
    for field, value in [("project_id", "q"), ("stem", "bass"), ("source_version", "2"),
                         ("semitones", 3.0), ("tempo", 1.1),
                         ("settings", R.RenderSettings(chunk_seconds=6))]:
        assert R.cache_key(**{**base, field: value}) != k
