// Playback engine, independent of the UI.
//
//   stem AudioBuffer -> SignalsmithStretch -> rtGain ─┐
//   HQ chunks (AudioBufferSourceNodes) -> hqGain ─────┴-> Gain (volume / mute / solo) -> master -> Analyser -> out
//
// Realtime path: one Signalsmith node per stem (buffer mode: input position,
// rate, semitones, loop). All nodes get the same scheduled changes at the same
// output time, so they stay in lockstep. Positions are seconds on the source
// timeline; the clock is anchored at the last scheduled change and integrated
// with the current rate, so changing tempo mid-play never jumps.
//
// HQ path (optional): the backend renders Rubber Band R2 chunks of 8 s (source
// time) for the current key/tempo. The realtime node keeps running underneath;
// at each chunk boundary a stem switches to its HQ chunk if it has arrived (the
// chunk has a baked fade-in, the realtime gain ramps down over the same 30 ms)
// and back to realtime if the next chunk is missing. Consecutive HQ chunks
// overlap by their baked crossfade and simply sum. Any change (seek, key,
// tempo, loop, pause) cuts HQ at the change's output time and re-arms.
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

type Voice = {
  name: string
  node: Stretch
  rtGain: GainNode
  hqGain: GainNode
  gain: GainNode
  state: StemState
  hqNeeded: boolean // this stem is pitched or stretched, so HQ chunks exist for it
  chunks: Map<number, AudioBuffer>
  sources: AudioBufferSourceNode[]
  mode: 'rt' | 'hq'
}

const LEAD = 0.06 // schedule this far ahead so the nodes can compensate their latency
const SAMPLE_RATE = 44100
export const HQ_CHUNK_SECONDS = 8 // must match backend render.RenderSettings.chunk_seconds
const HQ_HEADROOM = 0.5 // must match backend hq.HEADROOM (chunks are stored at -6 dB)
const XF = 0.03 // realtime <-> HQ crossfade, matches the chunks' baked fades
const HORIZON = 0.35 // how far ahead chunk boundaries are scheduled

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

  // HQ scheduler: next chunk boundary to decide, on a local clock that is
  // re-anchored at every loop wrap (sp at context time st).
  private hqEnabled = false
  private hqVersion = 0
  private sched: { idx: number; sp: number; st: number; wrapAt: number } | null = null

  constructor() {
    this.ctx = new AudioContext({ sampleRate: SAMPLE_RATE, latencyHint: 'interactive' })
    this.master = new GainNode(this.ctx)
    this.analyser = new AnalyserNode(this.ctx, { fftSize: 1024 })
    this.master.connect(this.analyser).connect(this.ctx.destination)
  }

  /** Replace all stems. */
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
      const rtGain = new GainNode(this.ctx, { gain: 1 })
      const hqGain = new GainNode(this.ctx, { gain: 0 })
      node.connect(rtGain).connect(gain)
      hqGain.connect(new GainNode(this.ctx, { gain: 1 / HQ_HEADROOM })).connect(gain)
      gain.connect(this.master)
      this.voices.push({ name: s.name, node, rtGain, hqGain, gain, state: { ...s.state },
        hqNeeded: false, chunks: new Map(), sources: [], mode: 'rt' })
    }
    this.p0 = 0
    this.t0 = this.ctx.currentTime
    this.applyGains()
    this.scheduleAll({ input: 0, rate: this.rate, ...this.loopParams() }, true)
  }

  unload(): void {
    for (const v of this.voices) {
      v.sources.forEach((s) => { try { s.stop() } catch { /* not started */ } })
      v.node.disconnect()
      v.gain.disconnect()
    }
    this.voices = []
    this.playing = false
    this.duration = 0
    this.sched = null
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
    this.hqCut(t)
    this.arm(t)
  }

  pause(): void {
    if (!this.playing) return
    const t = this.ctx.currentTime + LEAD
    const p = this.positionAt(t)
    this.voices.forEach((v) => v.node.schedule({ output: t, active: false }))
    this.hqCut(t)
    this.p0 = p
    this.playing = false
    this.sched = null
  }

  seek(seconds: number): void {
    const p = Math.max(0, Math.min(this.duration, seconds))
    if (this.playing) {
      const t = this.ctx.currentTime + LEAD
      this.scheduleAll({ input: p }, false, t)
      this.hqCut(t)
      this.p0 = p
      this.t0 = t
      this.arm(t)
    } else {
      this.p0 = p
    }
  }

  /** Call every animation frame: stops at the song end and schedules HQ switches. */
  tick(): void {
    if (this.playing && !this.loop.enabled && this.position >= this.duration - 0.005) {
      this.pause()
      this.p0 = this.duration
      return
    }
    if (this.playing && this.hqEnabled) this.scheduleHQ()
  }

  // ------------------------------------------------------------- parameters
  setTempo(rate: number): void {
    this.reanchor(() => { this.rate = rate })
    const t = this.ctx.currentTime + LEAD
    this.scheduleAll({ rate }, false, t)
    this.hqCut(t)
    this.arm(t)
  }

  setKey(semitones: number): void {
    this.semitones = semitones
    const t = this.ctx.currentTime + LEAD
    this.voices.forEach((v) => v.node.schedule({ output: t, semitones: this.semisFor(v) }))
    this.hqCut(t)
    this.arm(t)
  }

  setLoop(enabled: boolean, start: number, end: number): void {
    this.reanchor(() => { this.loop = { enabled, start, end } })
    const t = this.ctx.currentTime + LEAD
    this.scheduleAll(this.loopParams(), false, t)
    this.hqCut(t)
    this.arm(t)
  }

  setStem(name: string, patch: Partial<StemState>): void {
    const v = this.voices.find((x) => x.name === name)
    if (!v) return
    const keyChanged = patch.keyFollow !== undefined && patch.keyFollow !== v.state.keyFollow
    Object.assign(v.state, patch)
    this.applyGains()
    if (keyChanged) {
      const t = this.ctx.currentTime + LEAD
      v.node.schedule({ output: t, semitones: this.semisFor(v) })
      this.hqCut(t)
      this.arm(t)
    }
  }

  setQuality(q: Quality): void {
    this.quality = q
    for (const v of this.voices) v.node.configure(QUALITY[q])
  }

  setMaster(db: number): void {
    this.master.gain.setTargetAtTime(dbToGain(db), this.ctx.currentTime, 0.01)
  }

  /** Semitones each stem is shifted by right now. */
  stemSemitones(): Record<string, number> {
    return Object.fromEntries(this.voices.map((v) => [v.name, this.semisFor(v)]))
  }

  /** Peak of the master output over the last ~23 ms, 0..1+ (linear). */
  peak(): number {
    this.analyser.getFloatTimeDomainData(this.meterBuf)
    let m = 0
    for (const x of this.meterBuf) m = Math.max(m, Math.abs(x))
    return m
  }

  // ------------------------------------------------------------- HQ chunks
  setHQEnabled(on: boolean): void {
    this.hqEnabled = on
    const t = this.ctx.currentTime + LEAD
    this.hqCut(t)
    if (on) this.arm(t)
  }

  /** Forget all chunks; only chunks of `version` are accepted from now on. */
  hqReset(version: number): void {
    this.hqVersion = version
    this.hqCut(this.ctx.currentTime + LEAD)
    for (const v of this.voices) {
      v.chunks.clear()
      v.hqNeeded = this.semisFor(v) !== 0 || this.rate !== 1
    }
    if (this.playing) this.arm(this.ctx.currentTime + LEAD)
  }

  hqAdd(stem: string, version: number, index: number, buffer: AudioBuffer): void {
    if (version !== this.hqVersion) return
    this.voices.find((v) => v.name === stem)?.chunks.set(index, buffer)
  }

  /** For the timeline: does this stem use HQ chunks, and which are ready. */
  hqStatus(stem: string): { needed: boolean; ready: Map<number, AudioBuffer> } | null {
    const v = this.voices.find((x) => x.name === stem)
    return v ? { needed: this.hqEnabled && v.hqNeeded, ready: v.chunks } : null
  }

  /** Back to realtime at context time t (stops scheduled/playing HQ sources). */
  private hqCut(t: number): void {
    for (const v of this.voices) {
      for (const s of v.sources) { try { s.stop(t + 0.005) } catch { /* already stopped */ } }
      v.sources = []
      v.rtGain.gain.cancelScheduledValues(t)
      v.rtGain.gain.setValueAtTime(1, t)
      v.hqGain.gain.cancelScheduledValues(t)
      v.hqGain.gain.setValueAtTime(v.hqGain.gain.value, t)
      v.hqGain.gain.linearRampToValueAtTime(0, t + 0.005)
      v.mode = 'rt'
    }
    this.sched = null
  }

  /** Start deciding chunk boundaries after the state that holds from time t. */
  private arm(t: number): void {
    if (!this.playing || !this.hqEnabled) return
    const p = this.positionAt(t)
    const { enabled, start, end } = this.loop
    const looping = enabled && end > start && p < end
    this.sched = {
      idx: Math.floor(p / HQ_CHUNK_SECONDS) + 1,
      sp: p, st: t,
      wrapAt: looping ? t + (end - p) / this.rate : Infinity,
    }
  }

  private scheduleHQ(): void {
    const s = this.sched
    if (!s) return
    const now = this.ctx.currentTime
    const horizon = now + HORIZON
    const { start: ls, end: le } = this.loop
    for (let guard = 0; guard < 64; guard++) {
      const boundary = s.idx * HQ_CHUNK_SECONDS
      const at = s.st + (boundary - s.sp) / this.rate
      if (s.wrapAt <= horizon && s.wrapAt <= at) {
        // the loop jumps back before the next boundary: return to realtime there
        this.toRealtime(s.wrapAt, 0.005)
        s.sp = ls
        s.st = s.wrapAt
        s.idx = Math.floor(ls / HQ_CHUNK_SECONDS) + 1
        s.wrapAt += (le - ls) / this.rate
        continue
      }
      if (at > horizon || boundary >= this.duration) return
      if (at >= now + 0.01) this.switchAt(s.idx, at)
      s.idx++
    }
  }

  /** At boundary `idx` (context time t), each stem plays its HQ chunk if ready. */
  private switchAt(idx: number, t: number): void {
    for (const v of this.voices) {
      if (!v.hqNeeded) continue
      const buffer = v.chunks.get(idx)
      if (buffer) {
        const src = new AudioBufferSourceNode(this.ctx, { buffer })
        src.connect(v.hqGain)
        src.start(t)
        src.onended = () => { v.sources = v.sources.filter((x) => x !== src) }
        v.sources.push(src)
        if (v.mode === 'rt') {
          v.rtGain.gain.setValueAtTime(1, t)
          v.rtGain.gain.linearRampToValueAtTime(0, t + XF)
          v.hqGain.gain.setValueAtTime(1, t) // the chunk's own baked fade-in does the rest
          v.mode = 'hq'
        }
      } else if (v.mode === 'hq') {
        // the previous chunk's baked fade-out tail covers t..t+XF
        v.rtGain.gain.setValueAtTime(0, t)
        v.rtGain.gain.linearRampToValueAtTime(1, t + XF)
        v.hqGain.gain.setValueAtTime(1, t + XF)
        v.hqGain.gain.linearRampToValueAtTime(0, t + XF + 0.005)
        v.mode = 'rt'
      }
    }
  }

  private toRealtime(t: number, fade: number): void {
    for (const v of this.voices) {
      if (v.mode !== 'hq') continue
      for (const s of v.sources) { try { s.stop(t + fade) } catch { /* already stopped */ } }
      v.rtGain.gain.setValueAtTime(0, t)
      v.rtGain.gain.linearRampToValueAtTime(1, t + fade)
      v.hqGain.gain.setValueAtTime(1, t)
      v.hqGain.gain.linearRampToValueAtTime(0, t + fade)
      v.mode = 'rt'
    }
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
