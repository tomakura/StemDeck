// Musical helpers: key spelling / transposition, bar-beat positions, snapping.
import type { Analysis, KeySegment } from './api'

const PITCH = ['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B']
// Conventional spellings (fewest accidentals in the key signature).
const MAJOR_SPELL = ['C', 'Db', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B']
const MINOR_SPELL = ['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'G#', 'A', 'Bb', 'B']
const ALIASES: Record<string, number> = { Db: 1, 'D#': 3, Gb: 6, 'G#': 8, 'A#': 10 }

export type Key = { pc: number; minor: boolean }

/** "A minor" / "Eb major" (backend form) -> Key */
export function parseKey(name: string): Key | null {
  const [tonic, mode] = name.split(' ')
  const pc = PITCH.indexOf(tonic) >= 0 ? PITCH.indexOf(tonic) : ALIASES[tonic]
  if (pc === undefined || (mode !== 'major' && mode !== 'minor')) return null
  return { pc, minor: mode === 'minor' }
}

export const transpose = (k: Key, semis: number): Key => ({ pc: (((k.pc + semis) % 12) + 12) % 12, minor: k.minor })

/** Short display form: "B", "G#m". */
export function keyLabel(k: Key): string {
  return k.minor ? MINOR_SPELL[k.pc] + 'm' : MAJOR_SPELL[k.pc]
}

/** Backend form for overrides: "G# minor" is written with the backend's pitch names. */
export const keyToBackend = (k: Key) => `${PITCH[k.pc]} ${k.minor ? 'minor' : 'major'}`

export const ALL_KEYS: Key[] = [
  ...Array.from({ length: 12 }, (_, pc) => ({ pc, minor: false })),
  ...Array.from({ length: 12 }, (_, pc) => ({ pc, minor: true })),
]

// ---------------------------------------------------------------- beat grid

export class Grid {
  readonly beats: number[]
  readonly offset: number
  readonly perBar: number
  readonly period: number

  constructor(a: Pick<Analysis, 'beats' | 'downbeat_offset' | 'beats_per_bar' | 'bpm'>) {
    this.beats = a.beats
    this.offset = a.downbeat_offset
    this.perBar = a.beats_per_bar || 4
    this.period = a.bpm > 0 ? 60 / a.bpm : 0.5
  }

  /** Time of beat index i (extrapolates past both ends with the BPM period). */
  beatTime(i: number): number {
    const b = this.beats
    if (!b.length) return i * this.period
    if (i < 0) return b[0] + i * this.period
    if (i >= b.length) return b[b.length - 1] + (i - b.length + 1) * this.period
    return b[i]
  }

  /** Fractional beat index at time t. */
  beatAt(t: number): number {
    const b = this.beats
    if (!b.length) return t / this.period
    if (t < b[0]) return (t - b[0]) / this.period
    if (t >= b[b.length - 1]) return b.length - 1 + (t - b[b.length - 1]) / this.period
    let lo = 0, hi = b.length - 1
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1
      if (b[mid] <= t) lo = mid
      else hi = mid
    }
    return lo + (t - b[lo]) / (b[hi] - b[lo])
  }

  /** Bar index (0 = first downbeat; negative = pickup) and position in it. */
  barAt(t: number): { bar: number; beat: number; frac: number } {
    const x = this.beatAt(t) - this.offset
    const whole = Math.floor(x)
    return { bar: Math.floor(whole / this.perBar), beat: ((whole % this.perBar) + this.perBar) % this.perBar, frac: x - whole }
  }

  barTime(bar: number): number {
    return this.beatTime(this.offset + bar * this.perBar)
  }

  /** Displayed bar number: the bar containing the start of the song is bar 1
   *  (bar indices count from the first detected downbeat, so an intro before
   *  it would otherwise show negative numbers). */
  displayBar(bar: number): number {
    return bar - this.barAt(0).bar + 1
  }

  /** "bar.beat.16th", 1-based like a DAW. */
  format(t: number): string {
    const { bar, beat, frac } = this.barAt(t)
    return `${this.displayBar(bar)}.${beat + 1}.${Math.min(4, Math.floor(frac * 4) + 1)}`
  }

  snap(t: number): number {
    const i = Math.round(this.beatAt(t))
    return this.beatTime(i)
  }

  /** Beat index closest to t (for "make this the downbeat"). */
  nearestBeat(t: number): number {
    return Math.round(this.beatAt(t))
  }
}

export function segmentAtBar(segs: KeySegment[], bar: number): KeySegment | null {
  if (!segs.length) return null
  if (bar < segs[0].start_bar) return segs[0]
  for (const s of segs) if (bar >= s.start_bar && bar < s.end_bar) return s
  return segs[segs.length - 1]
}

export function formatTime(t: number): string {
  const m = Math.floor(t / 60)
  const s = t - m * 60
  return `${String(m).padStart(2, '0')}:${s.toFixed(1).padStart(4, '0')}`
}
