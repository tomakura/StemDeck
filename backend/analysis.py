"""Tempo / beat / downbeat / key analysis, run after separation.

- Beats: librosa beat tracking on the drum stem seeds a constant-tempo grid
  that is locked onto the onset envelope (the raw tracker can drift off the
  pulse); each grid beat then snaps to a transient within ±30 ms.
- Downbeat: 4/4 assumed. Picks the beat phase (0..3) whose beats carry the most
  low-frequency drum energy plus harmonic change (chords tend to change on 1).
- Key (with modulations): per-bar chroma of the non-drum stems -> correlation
  with the 24 Krumhansl-Kessler profiles -> folded to 12 key signatures
  (relative major/minor share notes and flip on thin harmony) -> Viterbi with
  a large change penalty, short segments merged away (both set by the
  sensitivity), then major vs relative minor chosen once per segment.

All times are seconds in the original (source) timeline.
"""
from __future__ import annotations

import numpy as np

ANALYSIS_SR = 22050
HOP = 512
BEATS_PER_BAR = 4
MIN_SEGMENT_BARS = 4
KEY_CHANGE_PENALTY = 6.0   # in units of (correlation * EMISSION_SCALE)
EMISSION_SCALE = 10.0

PITCH_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
KK_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KK_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def key_name(index: int) -> str:
    """0..11 = C..B major, 12..23 = C..B minor."""
    return f"{PITCH_NAMES[index % 12]} {'major' if index < 12 else 'minor'}"


def key_index(name: str) -> int:
    tonic, mode = name.split()
    if tonic not in PITCH_NAMES or mode not in ("major", "minor"):
        raise ValueError(f"bad key name: {name!r} (e.g. 'A minor', 'Eb major')")
    return PITCH_NAMES.index(tonic) + (12 if mode == "minor" else 0)


def _profiles() -> np.ndarray:
    """(24, 12) z-scored key profiles."""
    rows = [np.roll(KK_MAJOR, k) for k in range(12)] + [np.roll(KK_MINOR, k) for k in range(12)]
    p = np.array(rows)
    return (p - p.mean(1, keepdims=True)) / p.std(1, keepdims=True)


def _to_mono(audio: np.ndarray, sr: int) -> np.ndarray:
    import librosa
    mono = audio.mean(axis=0) if audio.ndim == 2 else audio
    if sr != ANALYSIS_SR:
        mono = librosa.resample(mono.astype(np.float32), orig_sr=sr, target_sr=ANALYSIS_SR)
    return mono.astype(np.float32)


# ---------------------------------------------------------------- beats

def track_beats(drums: np.ndarray) -> tuple[float, np.ndarray, float]:
    """mono drums at ANALYSIS_SR -> (bpm, beat_times, confidence)."""
    import librosa
    onset = librosa.onset.onset_strength(y=drums, sr=ANALYSIS_SR, hop_length=HOP)
    _, frames = librosa.beat.beat_track(onset_envelope=onset, sr=ANALYSIS_SR, hop_length=HOP)
    tracked = librosa.frames_to_time(frames, sr=ANALYSIS_SR, hop_length=HOP)
    if len(tracked) < 4:
        return 0.0, refine_beats(drums, tracked), 0.0
    # librosa's tracker can drop beats or drift up to half a beat off the
    # pulse for a while (seen on real songs), so indexing its beats 0..n and
    # fitting a line skews the tempo. Use it only for a first guess, then lock
    # a constant-tempo grid onto the onset envelope.
    period, phase = _fit_grid(onset, float(np.median(np.diff(tracked))))
    first, last = tracked[0], tracked[-1]
    k0 = int(np.ceil((first - phase) / period - 0.5))
    k1 = int(np.floor((last - phase) / period + 0.5))
    grid = phase + period * np.arange(k0, k1 + 1)
    grid = grid[(grid >= 0) & (grid < len(drums) / ANALYSIS_SR)]
    # The onset envelope lags the audio by about a frame; measure that lag on
    # beats that snap to a clear transient and shift the whole grid by it, so
    # beats without a nearby transient (breaks) still land on time.
    snapped = refine_beats(drums, grid, search=0.05)
    moved = snapped != grid
    if moved.any():
        grid = grid + float(np.median((snapped - grid)[moved]))
    times = refine_beats(drums, grid, search=0.03)
    # confidence: share of the tracker's beats that sit on the grid (±10% beat)
    dist = np.abs((tracked - phase + period / 2) % period - period / 2)
    confidence = float(np.mean(dist < 0.1 * period))
    return float(60.0 / period), times, confidence


def _fit_grid(onset: np.ndarray, period0: float) -> tuple[float, float]:
    """Find (period, phase) seconds of the pulse train that best lines up with
    the onset envelope, searching ±3% around period0."""
    fps = ANALYSIS_SR / HOP
    env = onset / (onset.max() + 1e-9)
    n = len(env)

    def score(period: float) -> tuple[float, float]:
        # sum envelope at grid points for every phase (in frames), vectorised
        p = period * fps
        phases = np.arange(0.0, p, 0.5)
        ks = np.arange(int(n / p) + 1)
        pos = np.rint(phases[:, None] + ks[None, :] * p).astype(int)
        valid = pos < n
        vals = np.where(valid, env[np.minimum(pos, n - 1)], 0.0).sum(axis=1) / ks.size
        i = int(np.argmax(vals))
        return float(vals[i]), phases[i] / fps

    best = (-1.0, period0, 0.0)
    for step in (0.002, 0.0002):  # coarse then fine relative period search
        centre = best[1] if best[0] >= 0 else period0
        span = 0.03 if step == 0.002 else 0.003
        for period in centre * (1 + np.arange(-span, span + step / 2, step)):
            s, ph = score(period)
            if s > best[0]:
                best = (s, period, ph)
    return best[1], best[2]


def refine_beats(y: np.ndarray, times: np.ndarray, search: float = 0.05) -> np.ndarray:
    """Snap frame-quantised beats (hop 512 ≈ 23 ms, and onset_strength lags by
    about a frame) to the steepest energy rise within ±search seconds."""
    if len(times) == 0:
        return times
    w = max(1, int(0.002 * ANALYSIS_SR))
    env = np.convolve(np.abs(y), np.ones(w) / w, "same")
    rise = np.diff(env, prepend=env[:1])
    s = int(search * ANALYSIS_SR)
    out = []
    for t in times:
        c = int(t * ANALYSIS_SR)
        a, b = max(0, c - s), min(len(rise), c + s)
        if b - a < 2:
            out.append(t)
            continue
        seg = rise[a:b]
        k = int(np.argmax(seg))
        # keep the original if there is no clear transient nearby
        out.append((a + k) / ANALYSIS_SR if seg[k] > 4 * (np.median(np.abs(seg)) + 1e-9) else t)
    return np.array(out)


def _band_energy_at(y: np.ndarray, times: np.ndarray, lo: float, hi: float, win: float = 0.07) -> np.ndarray:
    import librosa
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP))
    freqs = librosa.fft_frequencies(sr=ANALYSIS_SR, n_fft=2048)
    band = S[(freqs >= lo) & (freqs < hi)].sum(axis=0)
    frames = librosa.time_to_frames(times, sr=ANALYSIS_SR, hop_length=HOP)
    w = max(1, int(win * ANALYSIS_SR / HOP))
    return np.array([band[f:f + w].max() if f < len(band) else 0.0 for f in frames])


def estimate_downbeat(drums: np.ndarray, harmonic: np.ndarray | None, beats: np.ndarray) -> tuple[int, float]:
    """-> (offset 0..3 = index of the first downbeat in beats, confidence 0..1)."""
    import librosa
    if len(beats) < BEATS_PER_BAR * 2:
        return 0, 0.0
    kick = _band_energy_at(drums, beats, 20, 150)
    scores = np.zeros(BEATS_PER_BAR)
    kick_n = kick / (kick.mean() + 1e-9)
    for p in range(BEATS_PER_BAR):
        scores[p] += kick_n[p::BEATS_PER_BAR].mean()
    if harmonic is not None and np.any(harmonic):
        chroma = librosa.feature.chroma_cqt(y=harmonic, sr=ANALYSIS_SR, hop_length=HOP)
        frames = librosa.time_to_frames(beats, sr=ANALYSIS_SR, hop_length=HOP)
        sync = librosa.util.sync(chroma, frames, aggregate=np.median)  # segment before/after each beat
        sync = sync / (np.linalg.norm(sync, axis=0, keepdims=True) + 1e-9)
        # novelty at beat i = change between the segment ending at i and the one starting at i
        nov = np.r_[0.0, 1.0 - np.sum(sync[:, 1:] * sync[:, :-1], axis=0)]
        nov = nov[1:len(beats) + 1] if len(nov) > len(beats) else np.pad(nov, (0, len(beats) - len(nov)))
        nov_n = nov / (nov.mean() + 1e-9)
        for p in range(BEATS_PER_BAR):
            scores[p] += nov_n[p::BEATS_PER_BAR].mean()
    order = np.argsort(scores)[::-1]
    conf = float((scores[order[0]] - scores[order[1]]) / (scores[order[0]] + 1e-9))
    return int(order[0]), float(np.clip(conf, 0.0, 1.0))


def bar_starts(beats: np.ndarray, downbeat_offset: int) -> np.ndarray:
    return beats[downbeat_offset::BEATS_PER_BAR]


# ---------------------------------------------------------------- key

def bar_chroma(harmonic: np.ndarray, bars: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """-> ((n_bars, 12) chroma per bar, (n_bars,) energy per bar). Bar k spans
    bars[k]..bars[k+1]; the last bar runs to the end of the audio."""
    import librosa
    chroma = librosa.feature.chroma_cqt(y=harmonic, sr=ANALYSIS_SR, hop_length=HOP)
    rms = librosa.feature.rms(y=harmonic, hop_length=HOP)[0]
    edges = librosa.time_to_frames(np.r_[bars, len(harmonic) / ANALYSIS_SR], sr=ANALYSIS_SR, hop_length=HOP)
    edges = np.clip(edges, 0, chroma.shape[1])
    out, energy = [], []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            out.append(np.zeros(12)); energy.append(0.0); continue
        out.append(chroma[:, a:b].mean(axis=1))
        energy.append(float(rms[a:b].mean()) if b <= len(rms) else 0.0)
    return np.array(out), np.array(energy)


def key_correlations(chroma: np.ndarray) -> np.ndarray:
    """(n, 12) -> (n, 24) Pearson correlation with each key profile (0 for silent bars)."""
    prof = _profiles()
    c = chroma - chroma.mean(axis=1, keepdims=True)
    sd = c.std(axis=1, keepdims=True)
    z = np.divide(c, sd, out=np.zeros_like(c), where=sd > 1e-9)
    return z @ prof.T / 12.0


def viterbi_keys(corr: np.ndarray, penalty: float = KEY_CHANGE_PENALTY) -> np.ndarray:
    emis = corr * EMISSION_SCALE
    n, k = emis.shape
    score = emis[0].copy()
    back = np.zeros((n, k), dtype=int)
    for t in range(1, n):
        best_prev = int(np.argmax(score))
        stay = score
        switch = score[best_prev] - penalty
        back[t] = np.where(stay >= switch, np.arange(k), best_prev)
        score = np.maximum(stay, switch) + emis[t]
    path = np.empty(n, dtype=int)
    path[-1] = int(np.argmax(score))
    for t in range(n - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    return path


def _segments(path: np.ndarray) -> list[list[int]]:
    """-> [[start_bar, end_bar_exclusive, key], ...]"""
    segs = []
    for i, key in enumerate(path):
        if segs and segs[-1][2] == key:
            segs[-1][1] = i + 1
        else:
            segs.append([i, i + 1, int(key)])
    return segs


def merge_short(segs: list[list[int]], corr: np.ndarray, min_bars: int = MIN_SEGMENT_BARS) -> list[list[int]]:
    """Fold segments shorter than min_bars into the neighbour whose key explains them better."""
    segs = [s[:] for s in segs]
    while len(segs) > 1:
        lengths = [e - s for s, e, _ in segs]
        i = int(np.argmin(lengths))
        if lengths[i] >= min_bars:
            break
        s, e, _ = segs[i]
        candidates = [j for j in (i - 1, i + 1) if 0 <= j < len(segs)]
        j = max(candidates, key=lambda j: corr[s:e, segs[j][2]].sum())
        if j < i:
            segs[j][1] = e
        else:
            segs[j][0] = s
        del segs[i]
        # neighbours may now share a key
        k = 0
        while k < len(segs) - 1:
            if segs[k][2] == segs[k + 1][2]:
                segs[k][1] = segs[k + 1][1]
                del segs[k + 1]
            else:
                k += 1
    return segs


def _softmax_conf(corr_rows: np.ndarray, key: int) -> float:
    z = corr_rows * EMISSION_SCALE
    z = z - z.max(axis=1, keepdims=True)
    p = np.exp(z) / np.exp(z).sum(axis=1, keepdims=True)
    return float(p[:, key].mean())


# Modulation sensitivity -> (key-signature change penalty, minimum segment bars).
# "off" reports one key for the whole song.
KEY_SENSITIVITY = {"off": None, "low": (12.0, 16), "normal": (KEY_CHANGE_PENALTY, 8)}
DEFAULT_KEY_SENSITIVITY = "normal"


def signature_of(key: int) -> int:
    """Key index (0..23) -> key signature (major tonic 0..11)."""
    return key if key < 12 else (key - 12 + 3) % 12


def signature_correlations(corr: np.ndarray) -> np.ndarray:
    """(n, 24) -> (n, 12): best of the major key and its relative minor."""
    return np.maximum(corr[:, :12], corr[:, 12 + (np.arange(12) + 9) % 12])


def _mode_for(corr: np.ndarray, energy: np.ndarray, sig: int, s: int, e: int) -> int:
    """Pick major (sig) or its relative minor for bars s..e, energy-weighted."""
    w = energy[s:e] + 1e-6
    minor = 12 + (sig + 9) % 12
    return sig if float(w @ corr[s:e, sig]) >= float(w @ corr[s:e, minor]) else minor


def analyze_keys(harmonic: np.ndarray, bars: np.ndarray,
                 sensitivity: str = DEFAULT_KEY_SENSITIVITY) -> tuple[list[dict], dict | None]:
    if sensitivity not in KEY_SENSITIVITY:
        raise ValueError(f"key sensitivity must be one of {sorted(KEY_SENSITIVITY)}")
    if len(bars) == 0 or not np.any(harmonic):
        return [], None
    chroma, energy = bar_chroma(harmonic, bars)
    corr = key_correlations(chroma)
    sig = signature_correlations(corr)
    n = len(sig)
    params = KEY_SENSITIVITY[sensitivity]
    if params is None:
        w = energy + 1e-6
        sig_segs = [[0, n, int(np.argmax(w @ sig))]]
    else:
        penalty, min_bars = params
        # Full 24-key path (keeps C minor apart from C major's signature),
        # then relabel each key by its signature so relative major/minor
        # flips (same notes, common in thin intros) merge into one segment.
        path = np.array([signature_of(int(k)) for k in viterbi_keys(corr, penalty)])
        sig_segs = merge_short(_segments(path), sig, min_bars)
    segs = [[s, e, _mode_for(corr, energy, k, s, e)] for s, e, k in sig_segs]
    out = [{"start_bar": s, "end_bar": e, "key": key_name(k),
            "confidence": round(_softmax_conf(corr[s:e], k), 3)} for s, e, k in segs]
    # Main key: the one covering the most (energy-weighted) bars.
    weight: dict[int, float] = {}
    for s, e, k in segs:
        weight[k] = weight.get(k, 0.0) + float(energy[s:e].sum() + 1e-6 * (e - s))
    g = max(weight, key=weight.get)
    total = sum(weight.values())
    global_key = {"key": key_name(g), "confidence": round(weight[g] / total if total else 0.0, 3)}
    return out, global_key


# ---------------------------------------------------------------- entry

def analyze(stems: dict[str, np.ndarray], sr: int, *, key_sensitivity: str = DEFAULT_KEY_SENSITIVITY) -> dict:
    """stems: {name: (channels, n)} at sr. Uses 'drums' for rhythm and the rest for key."""
    if "drums" not in stems:
        raise ValueError("analysis needs a 'drums' stem")
    drums = _to_mono(stems["drums"], sr)
    others = [v for k, v in stems.items() if k != "drums"]
    harmonic = _to_mono(np.sum(others, axis=0), sr) if others else np.zeros_like(drums)

    bpm, beats, beat_conf = track_beats(drums)
    offset, down_conf = estimate_downbeat(drums, harmonic, beats)
    bars = bar_starts(beats, offset)
    segments, global_key = analyze_keys(harmonic, bars, key_sensitivity)
    return {
        "version": 1,
        "bpm": round(bpm, 2),
        "beats": [round(float(t), 4) for t in beats],
        "beats_per_bar": BEATS_PER_BAR,
        "downbeat_offset": offset,
        "beat_confidence": round(beat_conf, 3),
        "downbeat_confidence": round(down_conf, 3),
        "key_segments": segments,
        "global_key": global_key,
    }


# ---------------------------------------------------------------- user overrides

OVERRIDE_FIELDS = {"bpm", "downbeat_offset", "key_segments", "global_key"}


def validate_overrides(patch: dict, auto: dict | None) -> dict:
    """Normalise an override patch. None clears a field."""
    unknown = set(patch) - OVERRIDE_FIELDS
    if unknown:
        raise ValueError(f"unknown override fields: {sorted(unknown)}")
    out = {}
    for k, v in patch.items():
        if v is None:
            out[k] = None
        elif k == "bpm":
            v = float(v)
            if not 30 <= v <= 300:
                raise ValueError("bpm must be within 30..300")
            out[k] = v
        elif k == "downbeat_offset":
            v = int(v)
            if not 0 <= v < BEATS_PER_BAR:
                raise ValueError(f"downbeat_offset must be within 0..{BEATS_PER_BAR - 1}")
            out[k] = v
        elif k == "global_key":
            key_index(v)
            out[k] = v
        elif k == "key_segments":
            segs = sorted(({"start_bar": int(s["start_bar"]), "end_bar": int(s["end_bar"]),
                            "key": s["key"]} for s in v), key=lambda s: s["start_bar"])
            for s in segs:
                key_index(s["key"])
                if s["end_bar"] <= s["start_bar"] or s["start_bar"] < 0:
                    raise ValueError("each segment needs 0 <= start_bar < end_bar")
            for a, b in zip(segs, segs[1:]):
                if a["end_bar"] != b["start_bar"]:
                    raise ValueError("key segments must be contiguous")
            out[k] = segs
    return out


def effective(auto: dict | None, overrides: dict | None) -> dict | None:
    """Analysis with user overrides applied; what the UI should use.

    BPM override: ~x2 inserts midpoints between detected beats, ~/2 keeps every
    other beat (on the downbeat phase), anything else (tapped tempo) lays an even
    grid at that BPM anchored on the first downbeat."""
    if auto is None:
        return None
    o = {k: v for k, v in (overrides or {}).items() if v is not None}
    eff = dict(auto)
    beats = np.array(auto["beats"], dtype=float)
    offset = o.get("downbeat_offset", auto["downbeat_offset"])
    if "bpm" in o and auto["bpm"] > 0 and len(beats) >= 2:
        ratio = o["bpm"] / auto["bpm"]
        if abs(ratio - 2) < 0.03:
            mids = (beats[:-1] + beats[1:]) / 2
            beats = np.sort(np.r_[beats, mids])
            offset = offset * 2
        elif abs(ratio - 0.5) < 0.015:
            beats = beats[offset % 2::2]
            offset = offset // 2
        else:
            period = 60.0 / o["bpm"]
            anchor = beats[min(offset, len(beats) - 1)]
            start = anchor - period * np.floor(anchor / period)
            beats = np.arange(start, beats[-1] + period / 2, period)
            offset = int(round((anchor - start) / period))
        offset %= BEATS_PER_BAR
        eff["bpm"] = o["bpm"]
        eff["beats"] = [round(float(t), 4) for t in beats]
    eff["downbeat_offset"] = offset
    if "key_segments" in o:
        eff["key_segments"] = [dict(s, confidence=1.0) for s in o["key_segments"]]
    if "global_key" in o:
        eff["global_key"] = {"key": o["global_key"], "confidence": 1.0}
    return eff
