// Spike page: measures realtime pitch/tempo nodes and lets you audition the
// realtime -> HQ chunk switch. Not part of the product UI.
//
// rubberband-web 0.2.1 was tried first: in Chrome 156 / WebView2 it outputs
// silence (engine version 0, no error), so the spike moved to Signalsmith
// Stretch (MIT, official WASM/AudioWorklet build). See docs/spike.md.
import SignalsmithStretch from 'signalsmith-stretch'

const SR = 44100

type Stretch = AudioWorkletNode & {
  schedule(o: Record<string, number | boolean>): void
  start(when?: number): void
  stop(when?: number): void
  addBuffers(b: Float32Array[]): Promise<number>
  latency(): number
  inputTime: number
  configure(o: Record<string, unknown>): void
}
const makeStretch = (ctx: BaseAudioContext) =>
  (SignalsmithStretch as any)(ctx, { numberOfInputs: 1, outputChannelCount: [2] }) as Promise<Stretch>

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T
const log = (id: string, s: string) => { $(id).textContent += s + '\n' }
const channels = (b: AudioBuffer) => [b.getChannelData(0), b.getChannelData(1)]

/** Deterministic pseudo-music: a few partials + noise hits, different per stem. */
function synthStem(ctx: BaseAudioContext, i: number, seconds: number): AudioBuffer {
  const n = Math.floor(seconds * SR)
  const buf = ctx.createBuffer(2, n, SR)
  const base = 110 * Math.pow(2, i / 3)
  let seed = 1234 + i
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) * 2 - 1
  for (let ch = 0; ch < 2; ch++) {
    const d = buf.getChannelData(ch)
    for (let k = 0; k < n; k++) {
      const t = k / SR
      let v = 0.08 * Math.sin(2 * Math.PI * base * t) + 0.04 * Math.sin(2 * Math.PI * base * 1.5 * t + ch)
      const beat = (t * (2 + i * 0.5)) % 1
      if (beat < 0.03) v += 0.15 * rnd() * (1 - beat / 0.03)
      d[k] = v
    }
  }
  return buf
}

function rms(d: Float32Array, a: number, b: number) {
  let x = 0
  for (let k = a; k < b; k++) x += d[k] * d[k]
  return Math.sqrt(x / Math.max(1, b - a))
}

// ---------------------------------------------------------------- A. bench
/**
 * mode "buffer": one node per stem, each owns its stem buffer (rate+semitones inside the node).
 * mode "bus":    stems summed into `buses` live-input nodes (tempo via playbackRate upstream).
 * mode "none":   plain sources, baseline cost.
 */
async function renderOffline(mode: 'buffer' | 'bus' | 'none', n: number, seconds: number, semis: number, rate: number, buses = 2) {
  const ctx = new OfflineAudioContext(2, seconds * SR, SR)
  const stems = Array.from({ length: n }, (_, i) => synthStem(ctx, i, seconds / rate + 1))
  if (mode === 'buffer') {
    for (const s of stems) {
      const node = await makeStretch(ctx)
      await node.addBuffers(channels(s))
      node.schedule({ active: true, input: 0, rate, semitones: semis, output: 0 })
      node.connect(ctx.destination)
    }
  } else if (mode === 'bus') {
    const nodes = await Promise.all(Array.from({ length: Math.min(buses, n) }, () => makeStretch(ctx)))
    nodes.forEach((node, j) => {
      node.schedule({ active: true, semitones: j === 0 ? semis - 12 * Math.log2(rate) : -12 * Math.log2(rate), output: 0 })
      node.connect(ctx.destination)
    })
    stems.forEach((s, i) => {
      const src = new AudioBufferSourceNode(ctx, { buffer: s, playbackRate: rate })
      src.connect(nodes[i % nodes.length])
      src.start()
    })
  } else {
    for (const s of stems) {
      const src = new AudioBufferSourceNode(ctx, { buffer: s })
      src.connect(ctx.destination)
      src.start()
    }
  }
  const t0 = performance.now()
  const out = await ctx.startRendering()
  return { ms: performance.now() - t0, rms: rms(out.getChannelData(0), SR, (seconds - 1) * SR) }
}

/** Click at 3 s through a buffer-mode node scheduled at output 0: where does it land? */
async function bufferModeOffset(semis: number, rate: number): Promise<number> {
  const seconds = 6
  const ctx = new OfflineAudioContext(2, seconds * SR, SR)
  const buf = ctx.createBuffer(2, seconds * SR, SR)
  let seed = 7
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) * 2 - 1
  const at = 3 * SR
  for (let ch = 0; ch < 2; ch++) {
    const d = buf.getChannelData(ch)
    for (let k = 0; k < d.length; k++) d[k] = 0.01 * rnd()
    for (let k = 0; k < 400; k++) d[at + k] += 0.8 * rnd() * Math.exp(-k / 60)
  }
  const node = await makeStretch(ctx)
  await node.addBuffers(channels(buf))
  node.schedule({ active: true, input: 0, rate, semitones: semis, output: 0.5 })
  node.connect(ctx.destination)
  const out = (await ctx.startRendering()).getChannelData(0)
  const expected = 0.5 * SR + at / rate
  const w = 64
  let acc = 0
  for (let k = Math.floor(expected - 0.3 * SR); k < out.length; k++) {
    acc += Math.abs(out[k]) - (k - w >= 0 ? Math.abs(out[k - w]) : 0)
    if (acc / w > 0.1) return ((k - w / 2 - expected) / SR) * 1000
  }
  return NaN
}

$('bench').onclick = async () => {
  $('bench-out').textContent = ''
  const seconds = 20
  log('bench-out', `${seconds}s / +3 semitones, rate 1.1 / stereo / ${navigator.userAgent.match(/(Chrome|Edg)\/[\d.]+/g)?.join(' ')}`)
  for (const n of [1, 2, 4, 6]) {
    const base = await renderOffline('none', n, seconds, 0, 1)
    for (const mode of ['buffer', 'bus'] as const) {
      if (mode === 'bus' && n < 2) continue
      const r = await renderOffline(mode, n, seconds, 3, 1.1)
      const cost = Math.max(1, r.ms - base.ms)
      const ratio = (seconds * 1000) / cost
      const nodes = mode === 'buffer' ? n : 2
      log('bench-out', `${mode.padEnd(6)} stems=${n} nodes=${nodes}: ${r.ms.toFixed(0)} ms（素通し ${base.ms.toFixed(0)} ms）→ 実時間比 ×${ratio.toFixed(1)}、占有 ≒ ${(100 / ratio).toFixed(1)}%  rms=${r.rms.toFixed(3)}`)
    }
  }
  const probe = await makeStretch(new OfflineAudioContext(2, SR, SR))
  log('bench-out', `live-input latency(): ${(probe.latency() * 1000).toFixed(1)} ms`)
  for (const [s, r] of [[0, 1], [3, 1], [-5, 1], [2, 1.25], [0, 0.8]]) {
    log('bench-out', `buffer mode 時刻ずれ semis=${s} rate=${r}: ${(await bufferModeOffset(s, r)).toFixed(1)} ms`)
  }
  ;(window as any).benchDone = $('bench-out').textContent
}

// ---------------------------------------------------------------- B. live
let live: { ctx: AudioContext; nodes: Stretch[] } | null = null
const liveSemis = () => +$<HTMLInputElement>('live-semis').value
const liveRate = () => +$<HTMLInputElement>('live-tempo').value

function updateLive() {
  $('live-semis-v').textContent = String(liveSemis())
  $('live-tempo-v').textContent = liveRate().toFixed(2)
  live?.nodes.forEach((node, i) => node.schedule({ rate: liveRate(), semitones: i === 0 && live!.nodes.length > 1 ? 0 : liveSemis() }))
}
$('live-semis').oninput = updateLive
$('live-tempo').oninput = updateLive

$('live-start').onclick = async () => {
  if (live) await live.ctx.close()
  const n = +$<HTMLSelectElement>('live-n').value
  const ctx = new AudioContext({ sampleRate: SR, latencyHint: 'playback' })
  const nodes: Stretch[] = []
  for (let i = 0; i < n; i++) {
    const node = await makeStretch(ctx)
    await node.addBuffers(channels(synthStem(ctx, i, 30)))
    node.schedule({ loopStart: 0, loopEnd: 30 })
    node.connect(new GainNode(ctx, { gain: 1 / n })).connect(ctx.destination)
    nodes.push(node)
  }
  live = { ctx, nodes }
  const t = ctx.currentTime + 0.2
  nodes.forEach((node) => node.schedule({ active: true, input: 0, output: t }))
  updateLive()
  $('live-out').textContent = `buffer mode × ${n}（stem 0 はドラム扱いでキー固定）/ baseLatency ${(ctx.baseLatency * 1000).toFixed(1)} ms / outputLatency ${((ctx.outputLatency || 0) * 1000).toFixed(1)} ms`
}
$('live-stop').onclick = async () => { await live?.ctx.close(); live = null }

// ---------------------------------------------------------------- C. switch
type Manifest = {
  sr: number; semis: number; tempo: number; xfade: number
  source: string; full: string
  chunks: { index: number; out_start: number; out_len: number; file: string }[]
}
let sw: { m: Manifest; source: AudioBuffer; full: AudioBuffer; chunks: AudioBuffer[] } | null = null
let swCtx: AudioContext | null = null

async function loadBuf(ctx: BaseAudioContext, url: string) {
  return ctx.decodeAudioData(await (await fetch(url)).arrayBuffer())
}

$('sw-load').onclick = async () => {
  $('sw-out').textContent = ''
  const m: Manifest = await (await fetch('./out/manifest.json')).json()
  const tmp = new OfflineAudioContext(2, 1, SR)
  sw = {
    m,
    source: await loadBuf(tmp, './out/' + m.source),
    full: await loadBuf(tmp, './out/' + m.full),
    chunks: await Promise.all(m.chunks.map((c) => loadBuf(tmp, './out/' + c.file))),
  }
  log('sw-out', `loaded: semis ${m.semis}, tempo ${m.tempo}, ${m.chunks.length} chunks`)
  ;(window as any).swLoaded = true
}

async function play(mode: 'switch' | 'rt' | 'hq' | 'full') {
  if (!sw) return log('sw-out', '先に読み込んで')
  await swCtx?.close()
  const ctx = (swCtx = new AudioContext({ sampleRate: SR, latencyHint: 'playback' }))
  const { m } = sw
  const T0 = ctx.currentTime + 0.5 // >= node latency so its compensation is exact
  const lat = +$<HTMLInputElement>('sw-lat').value / 1000
  const xf = +$<HTMLInputElement>('sw-xf').value / 1000
  const gRT = new GainNode(ctx, { gain: 1 })
  const gHQ = new GainNode(ctx, { gain: 1 })
  gRT.connect(ctx.destination); gHQ.connect(ctx.destination)

  if (mode === 'full') {
    const s = new AudioBufferSourceNode(ctx, { buffer: sw.full })
    s.connect(gHQ); s.start(T0); return
  }
  if (mode !== 'hq') {
    const node = await makeStretch(ctx)
    await node.addBuffers(channels(sw.source))
    node.schedule({ active: true, input: 0, rate: m.tempo, semitones: m.semis, output: T0 })
    node.connect(gRT)
  }
  if (mode === 'rt') return
  // HQ output sample k plays at T0 + lat + k/sr; the realtime node is latency-compensated.
  const atOut = mode === 'hq' ? 0 : Math.round((+$<HTMLInputElement>('sw-at').value * SR) / m.tempo)
  const first = mode === 'hq' ? 0 : m.chunks.findIndex((c) => c.out_start >= atOut)
  if (first < 0) return log('sw-out', '切り替え位置が曲の外')
  m.chunks.slice(first).forEach((c, j) => {
    const s = new AudioBufferSourceNode(ctx, { buffer: sw!.chunks[first + j] })
    s.connect(gHQ)
    s.start(T0 + lat + c.out_start / SR)
  })
  if (mode === 'switch') {
    const Ts = T0 + lat + m.chunks[first].out_start / SR
    // HQ chunk has its baked sin fade-in; fade the realtime path out with cos.
    const steps = 64
    const curve = new Float32Array(steps).map((_, i) => Math.cos(((i / (steps - 1)) * Math.PI) / 2))
    gRT.gain.setValueCurveAtTime(curve, Ts, Math.max(0.005, xf))
    log('sw-out', `switch at ${(m.chunks[first].out_start / SR).toFixed(2)} s (output time)`)
  }
}
$('sw-play').onclick = () => play('switch')
$('sw-rt').onclick = () => play('rt')
$('sw-hq').onclick = () => play('hq')
$('sw-full').onclick = () => play('full')
$('sw-stop').onclick = async () => { await swCtx?.close(); swCtx = null }

// Offline version of the switch, for measuring alignment without listening:
// renders realtime-only and HQ-only for the same span and cross-correlates.
;(window as any).measureSwitchAlignment = async () => {
  if (!sw) throw new Error('load first')
  const { m } = sw
  const outLen = Math.min(sw.full.length, 20 * SR)
  const render = async (hq: boolean) => {
    const ctx = new OfflineAudioContext(2, outLen + SR, SR)
    if (hq) {
      m.chunks.forEach((c, j) => {
        const s = new AudioBufferSourceNode(ctx, { buffer: sw!.chunks[j] })
        s.connect(ctx.destination); s.start(0.5 + c.out_start / SR)
      })
    } else {
      const node = await makeStretch(ctx)
      await node.addBuffers(channels(sw!.source))
      node.schedule({ active: true, input: 0, rate: m.tempo, semitones: m.semis, output: 0.5 })
      node.connect(ctx.destination)
    }
    return (await ctx.startRendering()).getChannelData(0)
  }
  const [rt, hq] = [await render(false), await render(true)]
  const env = (d: Float32Array) => {
    const w = 1024, e = new Float32Array(d.length)
    let acc = 0
    for (let k = 0; k < d.length; k++) { acc += Math.abs(d[k]) - (k >= w ? Math.abs(d[k - w]) : 0); e[k] = acc / w }
    return e
  }
  const A = env(hq), B = env(rt)
  const res: number[] = []
  for (const t0 of [2, 6, 10, 14]) {
    const s = Math.floor((0.5 + t0) * SR), e = s + 3 * SR, max = 3000
    let best = 0, bestV = -Infinity
    for (let lag = -max; lag <= max; lag += 4) {
      let v = 0
      for (let k = s; k < e; k += 8) v += A[k] * B[k + lag]
      if (v > bestV) { bestV = v; best = lag }
    }
    res.push(+((best / SR) * 1000).toFixed(1))
  }
  return res // ms the realtime path lags the HQ path, at 2/6/10/14 s
}
