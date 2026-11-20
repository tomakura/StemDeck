// Playback engine, independent of the UI.
//
//   stem AudioBuffer -> SignalsmithStretch (buffer mode: input position, rate,
//   semitones, loop) -> Gain (volume / mute / solo) -> master Gain -> Analyser -> out
//
// One Stretch node per stem (spike: ~20% of the audio thread for 6 stems). All
// nodes get the same scheduled changes at the same output time, so they stay
// in lockstep. Positions are seconds on the source timeline; the clock is
// anchored at the last scheduled change and integrated with the current rate,
// so changing tempo mid-play never jumps.
import SignalsmithStretch from 'signalsmith-stretch'

type Stretch = AudioWorkletNode & {
  schedule(o: Record<string, number | boolean>): void
  addBuffers(b: Float32Array[]): Promise<number>
  configure(o: Record<string, number | boolean | string | null>): void
}

export type Quality = 'standard' | 'high'
// "high" keeps the default block but analyses 2x more often (more overlap,
// smoother tonal sound, about twice the CPU per stem).
const QUALITY: Record<Quality, Record<string, number | string | null>> = {
  standard: { blockMs: null, preset: 'default' },
  high: { blockMs: 120, intervalMs: 15 },
}

export type StemState = { gainDb: number; mute: boolean; solo: boolean; keyFollow: boolean }

type Voice = { name: string; node: Stretch; gain: GainNode; state: StemState }

const LEAD = 0.06 // schedule this far ahead so the nodes can compensate their latency
const SAMPLE_RATE = 44100

const dbToGain = (db: number) => (db <= -60 ? 0 : Math.pow(10, db / 20))

export class Engine {
  readonly ctx: AudioContext
  private master: GainNode
  private analyser: AnalyserNode
  private voices: Voice[] = []
  private meterBuf = new Float32Array(1024)

  duration = 0
  playing = false
  private quality: Quality = 'standard'
  private semitones = 0
  private rate = 1
  private loop = { enabled: false, start: 0, end: 0 }
  // clock anchor: at context time `t0` the input position was `p0`
  private t0 = 0
  private p0 = 0

  constructor() {
    this.ctx = new AudioContext({ sampleRate: SAMPLE_RATE, latencyHint: 'interactive' })
    this.master = new GainNode(this.ctx)
    this.analyser = new AnalyserNode(this.ctx, { fftSize: 1024 })
    this.master.connect(this.analyser).connect(this.ctx.destination)
  }

  /** Replace all stems. `buffers` maps stem name -> decoded audio. */
  async load(stems: { name: string; buffer: AudioBuffer; state: StemState }[]): Promise<void> {
    this.unload()
    this.duration = Math.max(0, ...stems.map((s) => s.buffer.duration))
    for (const s of stems) {
      const node = (await (SignalsmithStretch as unknown as (c: BaseAudioContext, o: object) => Promise<Stretch>)(
        this.ctx, { numberOfInputs: 1, outputChannelCount: [2] }))
      const ch = s.buffer.numberOfChannels > 1
        ? [s.buffer.getChannelData(0), s.buffer.getChannelData(1)]
        : [s.buffer.getChannelData(0), s.buffer.getChannelData(0)]
      await node.addBuffers(ch)
      node.configure(QUALITY[this.quality])
      const gain = new GainNode(this.ctx)
      node.connect(gain).connect(this.master)
      this.voices.push({ name: s.name, node, gain, state: { ...s.state } })
    }
    this.p0 = 0
    this.t0 = this.ctx.currentTime
    this.applyGains()
    this.scheduleAll({ input: 0, rate: this.rate, ...this.loopParams() }, true)
  }

  unload(): void {
    for (const v of this.voices) {
      v.node.disconnect()
      v.gain.disconnect()
    }
    this.voices = []
    this.playing = false
    this.duration = 0
  }

  // ------------------------------------------------------------- transport
  get position(): number {
    return this.positionAt(this.ctx.currentTime)
  }

  async play(): Promise<void> {
    if (this.playing || !this.voices.length) return
    await this.ctx.resume()
    let from = this.p0
    if (from >= this.duration - 0.01) from = this.loop.enabled ? this.loop.start : 0
    const t = this.ctx.currentTime + LEAD
    this.voices.forEach((v) => v.node.schedule({ output: t, active: true, input: from, rate: this.rate,
      semitones: this.semisFor(v), ...this.loopParams() }))
    this.p0 = from
    this.t0 = t
    this.playing = true
  }

  pause(): void {
    if (!this.playing) return
    const t = this.ctx.currentTime + LEAD
    const p = this.positionAt(t)
    this.voices.forEach((v) => v.node.schedule({ output: t, active: false }))
    this.p0 = p
    this.playing = false
  }

  seek(seconds: number): void {
    const p = Math.max(0, Math.min(this.duration, seconds))
    if (this.playing) {
      const t = this.ctx.currentTime + LEAD
      this.scheduleAll({ input: p }, false, t)
      this.p0 = p
      this.t0 = t
    } else {
      this.p0 = p
    }
  }

  /** Stop at the end of the song (call from a UI tick). */
  tick(): void {
    if (this.playing && !this.loop.enabled && this.position >= this.duration - 0.005) {
      this.pause()
      this.p0 = this.duration
    }
  }

  // ------------------------------------------------------------- parameters
  setTempo(rate: number): void {
    this.reanchor(() => { this.rate = rate })
    this.scheduleAll({ rate }, false)
  }

  setKey(semitones: number): void {
    this.semitones = semitones
    const t = this.ctx.currentTime + LEAD
    this.voices.forEach((v) => v.node.schedule({ output: t, semitones: this.semisFor(v) }))
  }

  setLoop(enabled: boolean, start: number, end: number): void {
    this.reanchor(() => { this.loop = { enabled, start, end } })
    this.scheduleAll(this.loopParams(), false)
  }

  setStem(name: string, patch: Partial<StemState>): void {
    const v = this.voices.find((x) => x.name === name)
    if (!v) return
    const keyChanged = patch.keyFollow !== undefined && patch.keyFollow !== v.state.keyFollow
    Object.assign(v.state, patch)
    this.applyGains()
    if (keyChanged) v.node.schedule({ output: this.ctx.currentTime + LEAD, semitones: this.semisFor(v) })
  }

  setQuality(q: Quality): void {
    this.quality = q
    for (const v of this.voices) v.node.configure(QUALITY[q])
  }

  setMaster(db: number): void {
    this.master.gain.setTargetAtTime(dbToGain(db), this.ctx.currentTime, 0.01)
  }

  /** Peak of the master output over the last ~23 ms, 0..1+ (linear). */
  peak(): number {
    this.analyser.getFloatTimeDomainData(this.meterBuf)
    let m = 0
    for (const x of this.meterBuf) m = Math.max(m, Math.abs(x))
    return m
  }

  // ------------------------------------------------------------- internals
  private semisFor(v: Voice): number {
    return v.state.keyFollow ? this.semitones : 0
  }

  private loopParams() {
    const { enabled, start, end } = this.loop
    // Signalsmith disables looping when start == end
    return enabled && end > start ? { loopStart: start, loopEnd: end } : { loopStart: 0, loopEnd: 0 }
  }

  private applyGains(): void {
    const anySolo = this.voices.some((v) => v.state.solo)
    const now = this.ctx.currentTime
    for (const v of this.voices) {
      const audible = !v.state.mute && (!anySolo || v.state.solo)
      v.gain.gain.setTargetAtTime(audible ? dbToGain(v.state.gainDb) : 0, now, 0.008)
    }
  }

  /** Input position heard at context time t (integrates rate, wraps the loop
   *  the same way the node does: only when playback started before loopEnd). */
  private positionAt(t: number): number {
    if (!this.playing) return this.p0
    let p = this.p0 + Math.max(0, t - this.t0) * this.rate
    const { enabled, start, end } = this.loop
    if (enabled && end > start && this.p0 < end && p >= end) p = start + ((p - start) % (end - start))
    return Math.min(p, this.duration)
  }

  /** Move the clock anchor to the next scheduled output time, then mutate. */
  private reanchor(mutate: () => void): void {
    if (this.playing) {
      const t = this.ctx.currentTime + LEAD
      this.p0 = this.positionAt(t)
      this.t0 = t
    }
    mutate()
  }

  private scheduleAll(params: Record<string, number | boolean>, immediate: boolean, at?: number): void {
    const t = immediate ? 0 : (at ?? this.ctx.currentTime + LEAD)
    this.voices.forEach((v) => v.node.schedule({ output: t, ...params }))
  }
}
