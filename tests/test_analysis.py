import numpy as np
import pytest

from backend import analysis as A

SR = 44100
NOTE = {n: i for i, n in enumerate(["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"])}


def drum_track(bpm, n_beats, first_beat=0.5, pickup=0, seed=0):
    """Kick on 1 (strong), snare on 2/4, hats on every beat. Beat `pickup` is
    the first downbeat. Returns (stereo audio, beat times, downbeat times)."""
    rng = np.random.default_rng(seed)
    period = 60 / bpm
    beats = first_beat + period * np.arange(n_beats)
    n = int((beats[-1] + 2) * SR)
    x = np.zeros(n, np.float32)
    for i, t in enumerate(beats):
        k = int(t * SR)
        pos = (i - pickup) % 4
        m = int(0.15 * SR)
        tt = np.arange(m) / SR
        if pos == 0:
            x[k:k + m] += 0.9 * np.sin(2 * np.pi * 55 * tt * (1 + 2 * np.exp(-tt / 0.02))) * np.exp(-tt / 0.08)
        elif pos == 2:
            x[k:k + m] += 0.35 * np.sin(2 * np.pi * 60 * tt) * np.exp(-tt / 0.06)
        if pos in (1, 3):
            s = int(0.1 * SR)
            x[k:k + s] += 0.4 * rng.standard_normal(s) * np.exp(-np.arange(s) / (0.03 * SR))
        h = int(0.03 * SR)
        x[k:k + h] += 0.1 * rng.standard_normal(h) * np.exp(-np.arange(h) / (0.005 * SR))
    downbeats = beats[pickup::4]
    return np.stack([x, x]), beats, downbeats


def chord_tone(freqs, seconds):
    t = np.arange(int(seconds * SR)) / SR
    env = np.minimum(1, t / 0.01) * np.exp(-t / (seconds * 1.5))
    y = sum(sum(0.15 / h * np.sin(2 * np.pi * f * h * t) for h in (1, 2, 3)) for f in freqs)
    return (y * env).astype(np.float32)


def chord(name):
    """'Am', 'C', 'E7' ... -> MIDI-ish frequencies (root in bass + triad/7th)."""
    root = name[0] + ("b" if len(name) > 1 and name[1] == "b" else "#" if len(name) > 1 and name[1] == "#" else "")
    rest = name[len(root):]
    r = NOTE[root]
    ivs = [0, 3, 7] if rest.startswith("m") else [0, 4, 7]
    if rest.endswith("7"):
        ivs.append(10)
    f = lambda pc, octave: 440 * 2 ** ((pc - 9) / 12 + octave - 4)
    return [f(r, 2)] + [f(r + iv, 4) for iv in ivs]


def harmonic_track(chords_per_bar, bpm, first_downbeat):
    bar = 4 * 60 / bpm
    start = int(first_downbeat * SR)
    n = start + int((len(chords_per_bar) * bar + 2) * SR)
    x = np.zeros(n, np.float32)
    for i, c in enumerate(chords_per_bar):
        y = chord_tone(chord(c), bar)
        k = start + int(i * bar * SR)
        x[k:k + len(y)] += y
    return np.stack([x, x])


def song(chords_per_bar, bpm=120, pickup=1):
    n_beats = pickup + 4 * len(chords_per_bar)
    drums, beats, downbeats = drum_track(bpm, n_beats, pickup=pickup)
    harm = harmonic_track(chords_per_bar, bpm, downbeats[0])
    n = max(drums.shape[1], harm.shape[1])
    pad = lambda a: np.pad(a, ((0, 0), (0, n - a.shape[1])))
    return {"drums": pad(drums), "other": pad(harm), "bass": np.zeros((2, n), np.float32)}, beats, downbeats


A_MINOR = ["Am", "Dm", "E7", "Am"]
C_MINOR = ["Cm", "Fm", "G7", "Cm"]
C_MAJOR = ["C", "F", "G7", "C"]


@pytest.mark.parametrize("bpm", [84, 97, 120, 128, 150])
def test_bpm_within_one_and_beats_on_time(bpm):
    drums, beats, _ = drum_track(bpm, 64)
    est, detected, conf = A.track_beats(A._to_mono(drums, SR))
    assert abs(est - bpm) <= 1.0, est  # spec: within ±1 BPM (measured: exact to 0.01)
    # every detected beat lies on a true beat (refined from ~25 ms frame lag)
    err = np.abs(detected[:, None] - beats[None, :]).min(axis=1)
    assert np.median(err) < 0.003 and err.max() < 0.01
    assert conf > 0.5


def test_grid_survives_break_and_offbeat_section():
    """Real-song regression: the raw tracker drifted ~half a beat off the pulse
    through a section, which skewed a line fit over beat indices (86.65 BPM
    instead of 87.0, confidence 0). The grid fit must stay on the true pulse."""
    bpm = 87.0
    drums, beats, _ = drum_track(bpm, 140, seed=1)
    x = drums[0].copy()
    period = 60 / bpm
    a, b = int(beats[50] * SR) - 2000, int(beats[58] * SR) - 2000
    x[a:b] = 0  # 8-beat break with no drums
    rng = np.random.default_rng(5)
    for t in beats[70:100] + period / 2:  # loud off-beat hats
        k, h = int(t * SR), int(0.04 * SR)
        x[k:k + h] += 0.5 * rng.standard_normal(h) * np.exp(-np.arange(h) / (0.008 * SR))
    est, detected, conf = A.track_beats(A._to_mono(np.stack([x, x]), SR))
    assert abs(est - bpm) < 0.1, est
    err = np.abs(detected[:, None] - beats[None, :]).min(axis=1)
    assert np.percentile(err, 95) < 0.01, np.percentile(err, 95)
    assert conf > 0.5


@pytest.mark.parametrize("pickup", [0, 1, 3])
def test_downbeat_found(pickup):
    stems, beats, downbeats = song(A_MINOR * 4, bpm=110, pickup=pickup)
    res = A.analyze(stems, SR)
    first = res["beats"][res["downbeat_offset"]]
    assert np.abs(downbeats - first).min() < 0.04, (first, downbeats[:3])


def test_single_key_stays_one_segment():
    stems, *_ = song(A_MINOR * 4)
    res = A.analyze(stems, SR)
    assert [s["key"] for s in res["key_segments"]] == ["A minor"]
    assert res["global_key"]["key"] == "A minor"


def test_borrowed_chord_does_not_flicker():
    prog = C_MAJOR * 2 + ["C", "Fm", "C", "G7"] + C_MAJOR  # one bar of borrowed iv
    stems, *_ = song(prog)
    res = A.analyze(stems, SR)
    assert [s["key"] for s in res["key_segments"]] == ["C major"], res["key_segments"]


def test_modulation_splits_into_two_segments():
    stems, *_ = song(A_MINOR * 2 + C_MINOR * 2)  # 8 bars A minor -> 8 bars C minor
    res = A.analyze(stems, SR)
    segs = res["key_segments"]
    assert [s["key"] for s in segs] == ["A minor", "C minor"], segs
    assert abs(segs[1]["start_bar"] - 8) <= 1, segs
    assert segs[0]["start_bar"] == 0 and segs[-1]["end_bar"] >= 15
    assert all(0 < s["confidence"] <= 1 for s in segs)


B_MAJOR = ["B", "E", "F#7", "B"]
G_SHARP_MINOR = ["Abm", "C#m", "Eb7", "Abm"]  # G#m, C#m, D#7 in the helper's spelling


def test_relative_minor_section_is_not_a_modulation():
    """Real-song regression: a thin intro/outro in the relative minor (G#m in
    a B major song) was reported as two modulations."""
    stems, *_ = song(G_SHARP_MINOR * 2 + B_MAJOR * 4 + G_SHARP_MINOR * 2)
    res = A.analyze(stems, SR)
    segs = res["key_segments"]
    assert len(segs) == 1, segs
    assert segs[0]["key"] in ("B major", "Ab minor")


@pytest.mark.parametrize("sensitivity,expected", [("off", 1), ("low", 1), ("normal", 2)])
def test_key_sensitivity(sensitivity, expected):
    # 8 bars A minor -> 8 bars C minor: "low" needs 16-bar sections, "off" never splits
    stems, *_ = song(A_MINOR * 2 + C_MINOR * 2)
    segs = A.analyze(stems, SR, key_sensitivity=sensitivity)["key_segments"]
    assert len(segs) == expected, segs
    assert segs[0]["start_bar"] == 0 and segs[-1]["end_bar"] >= 15


def test_key_names_round_trip():
    for i in range(24):
        assert A.key_index(A.key_name(i)) == i
    with pytest.raises(ValueError):
        A.key_index("H minor")


# ---------------------------------------------------------------- overrides

AUTO = {"bpm": 120.0, "beats": [0.5 + 0.5 * i for i in range(17)], "beats_per_bar": 4,
        "downbeat_offset": 1, "key_segments": [{"start_bar": 0, "end_bar": 4, "key": "A minor", "confidence": 0.7}],
        "global_key": {"key": "A minor", "confidence": 0.9}}


def test_override_double_and_half_tempo():
    eff = A.effective(AUTO, {"bpm": 240})
    assert eff["bpm"] == 240 and len(eff["beats"]) == 33 and eff["beats"][1] == 0.75
    assert eff["beats"][eff["downbeat_offset"]] == 1.0  # same downbeat time as before
    eff = A.effective(AUTO, {"bpm": 60})
    assert eff["beats"][0] == 1.0 and eff["beats"][1] == 2.0  # kept the downbeat phase


def test_override_tapped_bpm_and_downbeat_and_keys():
    eff = A.effective(AUTO, {"bpm": 100, "downbeat_offset": 2})
    assert eff["bpm"] == 100
    assert np.allclose(np.diff(eff["beats"]), 0.6, atol=1e-3)
    assert abs(eff["beats"][eff["downbeat_offset"]] - 1.5) < 1e-3  # anchored on the chosen downbeat
    eff = A.effective(AUTO, {"key_segments": [{"start_bar": 0, "end_bar": 2, "key": "A minor"},
                                              {"start_bar": 2, "end_bar": 4, "key": "C major"}],
                             "global_key": "C major"})
    assert [s["key"] for s in eff["key_segments"]] == ["A minor", "C major"]
    assert eff["global_key"]["key"] == "C major"
    assert A.effective(AUTO, {"bpm": None}) == {**AUTO}


@pytest.mark.parametrize("bad", [{"bpm": 5}, {"downbeat_offset": 4}, {"global_key": "X"}, {"foo": 1},
                                 {"key_segments": [{"start_bar": 0, "end_bar": 2, "key": "A minor"},
                                                   {"start_bar": 3, "end_bar": 4, "key": "A minor"}]}])
def test_override_validation(bad):
    with pytest.raises(ValueError):
        A.validate_overrides(bad, AUTO)
