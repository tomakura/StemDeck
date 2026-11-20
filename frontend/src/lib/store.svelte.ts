// App state + actions. Components read `app` and call the functions below;
// the engine is driven only from here.
import { Engine } from '../audio/engine'
import {
  api, connectEvents, native, type AnalysisView, type ModelInfo, type ModelStatus, type Peaks, type Project, type ProjectSummary,
  type ServerEvent, type Settings,
} from './api'
import { Grid, keyToBackend, parseKey, segmentAtBar, transpose, type Key } from './music'

export const app = $state({
  project: null as Project | null,
  analysis: null as AnalysisView | null,
  peaks: null as Peaks | null,
  recent: [] as ProjectSummary[],
  loading: false,
  // transport mirror for the UI (engine is the source of truth while playing)
  playing: false,
  position: 0,
  duration: 0,
  peak: 0, // decayed master peak for the meter
  clip: false, // held ~1 s after the master output reaches 0 dBFS
  // view prefs
  rulerBars: true,
  snap: true,
  // background work
  job: null as { id: number; kind: string; progress: number; label: string; phase?: 'download' | 'separate' } | null,
  error: null as string | null,
  notice: null as string | null,
  dialog: null as null | 'import' | 'reseparate' | 'settings' | 'shortcuts',
  settings: null as Settings | null,
  models: [] as ModelInfo[],
  modelStatus: {} as Record<string, ModelStatus>,
  downloads: {} as Record<string, { job: number; progress: number }>, // model id -> running download
  pendingImport: null as { path?: string; file?: File; name: string } | null,
})

let engine: Engine | null = null
function getEngine(): Engine {
  if (!engine) {
    engine = new Engine()
    if (app.settings) engine.setQuality(app.settings.realtime_quality)
    if (import.meta.env.DEV) (window as unknown as { __engine: Engine }).__engine = engine // for debugging
  }
  return engine
}

// ---------------------------------------------------------------- derived helpers

export function grid(): Grid | null {
  const a = app.analysis?.effective
  return a ? new Grid(a) : null
}

export function originalBpm(): number | null {
  return app.analysis?.effective?.bpm ?? null
}

/** Key at time t on the source timeline, before transposition. */
export function keyAt(t: number): Key | null {
  const a = app.analysis?.effective
  if (!a) return null
  const g = new Grid(a)
  const seg = segmentAtBar(a.key_segments, g.barAt(t).bar)
  return parseKey(seg?.key ?? a.global_key?.key ?? '')
}

export const transposedKeyAt = (t: number) => {
  const k = keyAt(t)
  return k && app.project ? transpose(k, app.project.key) : null
}

const sr = () => app.project?.sample_rate ?? 44100
export const loopSeconds = () => {
  const l = app.project?.loop
  return l ? { enabled: l.enabled, start: l.start / sr(), end: l.end / sr() } : { enabled: false, start: 0, end: 0 }
}

// ---------------------------------------------------------------- persistence

let saveTimer: ReturnType<typeof setTimeout> | null = null
let pendingPatch: Record<string, any> = {}

function persist(patch: Record<string, any>) {
  if (!app.project) return
  // merge nested mixer patches
  if (patch.mixer) {
    const m = (pendingPatch.mixer ??= { stems: {} })
    for (const [k, v] of Object.entries(patch.mixer.stems ?? {})) m.stems[k] = { ...(m.stems[k] ?? {}), ...(v as object) }
    if (patch.mixer.master_db !== undefined) m.master_db = patch.mixer.master_db
    delete patch.mixer
  }
  Object.assign(pendingPatch, patch)
  const id = app.project.id
  if (saveTimer) clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    const body = pendingPatch
    pendingPatch = {}
    api.updateProject(id, body).catch((e) => (app.error = `保存に失敗しました: ${e.message}`))
  }, 400)
}

// ---------------------------------------------------------------- open / import

export async function refreshRecent() {
  try { app.recent = await api.listProjects() } catch (e: any) { app.error = e.message }
}

export async function openProject(id: string, resume?: { position: number; playing: boolean }) {
  app.loading = true
  app.error = null
  try {
    const project = await api.getProject(id)
    if (project.status !== 'ready') throw new Error(project.status === 'separating' ? 'まだ分離中です' : `このプロジェクトは開けません（${project.status}）`)
    const [peaks, analysis] = await Promise.all([api.peaks(id), api.analysis(id)])
    const eng = getEngine()
    eng.pause()
    const decoded = await Promise.all(project.stems.map(async (name) => {
      const res = await fetch(api.stemUrl(id, name))
      const buffer = await eng.ctx.decodeAudioData(await res.arrayBuffer())
      const m = project.mixer.stems[name]
      return { name, buffer, state: { gainDb: m.gain_db, mute: m.mute, solo: m.solo, keyFollow: m.key_follow } }
    }))
    await eng.load(decoded)
    eng.setKey(project.key)
    eng.setTempo(project.tempo)
    eng.setMaster(project.mixer.master_db)
    app.project = project
    app.peaks = peaks
    app.analysis = analysis
    app.duration = eng.duration
    app.position = 0
    app.playing = false
    const l = loopSeconds()
    eng.setLoop(l.enabled, l.start, l.end)
    refreshHQ()
    localStorageSet('lastProject', id)
    if (resume) {
      eng.seek(resume.position)
      app.position = resume.position
      if (resume.playing) { await eng.play(); app.playing = eng.playing }
    }
  } catch (e: any) {
    app.error = e.message
  } finally {
    app.loading = false
  }
}

/** File > Open audio: pick a file (native dialog in the app window, <input> in a browser). */
export async function chooseAudio(fallbackInput: () => Promise<File | null>) {
  const n = native()
  if (n) {
    const path = await n.pick_audio_file()
    if (path) app.pendingImport = { path, name: path.split(/[\\/]/).pop() ?? path }
  } else {
    const file = await fallbackInput()
    if (file) app.pendingImport = { file, name: file.name }
  }
  if (app.pendingImport) app.dialog = 'import'
}

export async function startImport(modelId: string) {
  const p = app.pendingImport
  const model = app.models.find((m) => m.id === modelId)
  app.dialog = null
  app.pendingImport = null
  if (!p || !model) return
  try {
    const r = p.path ? await api.createFromPath(p.path, model) : await api.upload(p.file!, model)
    app.job = { id: r.job, kind: 'separate', progress: 0, label: `分離中: ${p.name}` }
    awaiting = r.project.id
  } catch (e: any) {
    app.error = e.message
  }
}

let awaiting: string | null = null

/** Analysis > Change model: separate the open project again (old stems keep playing meanwhile). */
export async function reseparate(modelId: string) {
  const p = app.project
  const model = app.models.find((m) => m.id === modelId)
  app.dialog = null
  if (!p || !model) return
  try {
    const r = await api.reseparate(p.id, model)
    app.job = { id: r.job, kind: 'reseparate', progress: 0, label: `分け直し中: ${model.label}（${model.stems.length}ステム）` }
  } catch (e: any) {
    app.error = e.message
  }
}

export const modelLabel = (id: string | undefined) => app.models.find((m) => m.id === id)?.label ?? id ?? ''

export function cancelJob() {
  if (app.job) api.cancelJob(app.job.id).catch(() => {})
}

function onEvent(e: ServerEvent) {
  if (e.type === 'job' && e.kind === 'download' && e.model) {
    onDownloadEvent(e)
    return
  }
  if (e.type === 'project' && e.status === 'ready') refreshModelStatus() // a separation may have fetched weights
  if (e.type === 'job') {
    const job = app.job
    // a separation that first fetches its model says so in the label
    if (job && e.id === job.id && e.state === 'running' && (job.kind === 'separate' || job.kind === 'reseparate')) {
      job.phase = e.phase ?? job.phase
    }
    if (!job || e.id !== job.id) return
    if (e.state === 'running') job.progress = e.progress ?? job.progress
    else if (e.state === 'error') { app.error = `処理に失敗しました: ${e.error}`; app.job = null }
    else if (e.state === 'cancelled') app.job = null
    else if (e.state === 'done' && job.kind === 'export') {
      app.job = null
      const r = e.result as { path?: string; peak_db?: number } | undefined
      app.notice = `書き出しました: ${r?.path ?? ''}` + (r?.peak_db !== undefined && r.peak_db > 0 ? `（ピーク ${r.peak_db.toFixed(1)} dBFS：音割れしています。マスターを下げてください）` : '')
    }
  } else if (e.type === 'project' && e.reseparated !== undefined) {
    if (app.job?.kind === 'reseparate') app.job = null
    if (e.reseparated && e.id === app.project?.id) {
      openProject(e.id, { position: app.position, playing: app.playing })
      app.notice = '新しいステムに差し替えました'
    } else if (!e.reseparated && e.error) {
      app.error = `分け直しに失敗しました（今のステムはそのまま）: ${e.error}`
    }
    refreshRecent()
  } else if (e.type === 'project' && e.id === awaiting) {
    if (e.status === 'ready') {
      awaiting = null
      app.job = null
      refreshRecent()
      openProject(e.id)
    } else if (e.status === 'error' || e.status === 'cancelled') {
      awaiting = null
      app.job = null
      if (e.status === 'error') app.error = `分離に失敗しました: ${e.error}`
    }
  } else if (e.type === 'hq') {
    onHQChunk(e)
  } else if (e.type === 'analysis' && e.id === app.project?.id) {
    if (e.status === 'ready' || e.status === 'error') api.analysis(e.id).then((a) => (app.analysis = a))
  }
}

// ---------------------------------------------------------------- HQ playback

let hqVersion = 0
let hqTimer: ReturnType<typeof setTimeout> | null = null
let hqFetched = new Set<string>()

/** Key/tempo/key-follow/setting changed: drop HQ chunks and ask for new ones. */
function refreshHQ() {
  const eng = engine
  const p = app.project
  if (!eng || !p) return
  hqVersion++
  hqFetched = new Set()
  const on = app.settings?.hq_playback ?? false
  eng.setHQEnabled(on)
  eng.hqReset(hqVersion)
  if (hqTimer) clearTimeout(hqTimer)
  const semis = eng.stemSemitones()
  const needed = p.tempo !== 1 || Object.values(semis).some((s) => s !== 0)
  if (!on || !needed) {
    api.cancelHQ(p.id).catch(() => {})
    return
  }
  scheduleHQRequest(300)
}

/** Ask the backend to (re)start rendering for the current version, nearest the playhead first. */
function scheduleHQRequest(delay: number) {
  const eng = engine
  const p = app.project
  if (!eng || !p) return
  if (hqTimer) clearTimeout(hqTimer)
  const version = hqVersion
  hqTimer = setTimeout(() => {
    api.requestHQ(p.id, { version, tempo: p.tempo, semis: eng.stemSemitones(), position: app.position })
      .catch((e) => (app.error = `高音質版を作れませんでした: ${e.message}`))
  }, delay)
}

async function onHQChunk(e: Extract<ServerEvent, { type: 'hq' }>) {
  if (!engine || e.project !== app.project?.id || e.version !== hqVersion) return
  const key = `${e.stem}:${e.index}`
  if (hqFetched.has(key)) return
  hqFetched.add(key)
  try {
    const res = await fetch(api.url(e.url))
    const buffer = await engine.ctx.decodeAudioData(await res.arrayBuffer())
    engine.hqAdd(e.stem, e.version, e.index, buffer)
  } catch {
    hqFetched.delete(key) // a later announcement may retry
  }
}

export const hqStatus = (stem: string) => engine?.hqStatus(stem) ?? null

// ---------------------------------------------------------------- transport

export function togglePlay() {
  const eng = engine
  if (!eng || !app.project) return
  if (eng.playing) eng.pause()
  else eng.play()
  app.playing = eng.playing
}

export function seek(t: number, snap = app.snap) {
  const g = grid()
  const target = snap && g ? g.snap(t) : t
  engine?.seek(target)
  app.position = target
  // re-prioritise HQ rendering around the new position (cached chunks are re-sent quickly)
  if (app.settings?.hq_playback && app.project && (app.project.tempo !== 1 || app.project.key !== 0)) scheduleHQRequest(500)
}

export function toStart() {
  const l = loopSeconds()
  seek(l.enabled ? l.start : 0, false)
}

let clipUntil = 0
export function frame() {
  if (!engine) return
  engine.tick()
  app.playing = engine.playing
  app.position = engine.position
  const pk = engine.peak()
  app.peak = Math.max(pk, app.peak * 0.85)
  const now = performance.now()
  if (pk >= 1) clipUntil = now + 1000
  app.clip = now < clipUntil
}

// ---------------------------------------------------------------- key / tempo

export function setKey(semis: number) {
  if (!app.project) return
  const k = Math.max(-12, Math.min(12, Math.round(semis)))
  if (k === app.project.key) return
  app.project.key = k
  engine?.setKey(k)
  persist({ key: k })
  refreshHQ()
}

export function setTempo(rate: number) {
  if (!app.project) return
  const r = Math.max(0.5, Math.min(1.5, rate))
  if (r === app.project.tempo) return
  app.project.tempo = r
  engine?.setTempo(r)
  persist({ tempo: r })
  refreshHQ()
}

/** Set the playback tempo as a BPM (needs the analysed original BPM). */
export function setBpm(bpm: number) {
  const o = originalBpm()
  if (o) setTempo(bpm / o)
}

// ---------------------------------------------------------------- loop

function writeLoop(enabled: boolean, start: number, end: number) {
  if (!app.project) return
  const s = sr()
  const loop = { enabled, start: Math.round(start * s), end: Math.round(end * s) }
  app.project.loop = loop
  engine?.setLoop(enabled, start, end)
  persist({ loop })
}

export function toggleLoop() {
  const l = loopSeconds()
  let { start, end } = l
  if (end <= start) { start = 0; end = app.duration }
  writeLoop(!l.enabled, start, end)
}

export function setLoopPoint(which: 'a' | 'b', t: number = app.position) {
  const g = grid()
  const p = app.snap && g ? g.snap(t) : t
  const l = loopSeconds()
  let { start, end } = l
  if (end <= start) { start = 0; end = app.duration }
  if (which === 'a') start = Math.min(p, end - 0.05)
  else end = Math.max(p, start + 0.05)
  writeLoop(l.enabled, start, end)
}

export function setLoopRange(a: number, b: number, enable = true) {
  const g = grid()
  let [s, e] = a < b ? [a, b] : [b, a]
  if (app.snap && g) { s = g.snap(s); e = g.snap(e) }
  if (e - s < 0.05) return
  writeLoop(enable, s, e)
}

export function clearLoop() {
  writeLoop(false, 0, app.duration)
}

// ---------------------------------------------------------------- mixer

export function setStem(name: string, patch: Partial<{ gain_db: number; mute: boolean; solo: boolean; key_follow: boolean }>) {
  if (!app.project) return
  Object.assign(app.project.mixer.stems[name], patch)
  engine?.setStem(name, {
    ...(patch.gain_db !== undefined && { gainDb: patch.gain_db }),
    ...(patch.mute !== undefined && { mute: patch.mute }),
    ...(patch.solo !== undefined && { solo: patch.solo }),
    ...(patch.key_follow !== undefined && { keyFollow: patch.key_follow }),
  })
  persist({ mixer: { stems: { [name]: patch } } })
  if (patch.key_follow !== undefined) refreshHQ()
}

export function setMaster(db: number) {
  if (!app.project) return
  app.project.mixer.master_db = db
  engine?.setMaster(db)
  persist({ mixer: { master_db: db } })
}

// ---------------------------------------------------------------- analysis corrections

async function override(patch: Record<string, unknown>) {
  if (!app.project) return
  try { app.analysis = await api.setOverrides(app.project.id, patch) } catch (e: any) { app.error = e.message }
}

export const doubleBpm = () => { const o = originalBpm(); if (o) override({ bpm: o * 2 }) }
export const halveBpm = () => { const o = originalBpm(); if (o) override({ bpm: o / 2 }) }
export const setOriginalBpm = (bpm: number) => override({ bpm })
export const resetBpm = () => override({ bpm: null })

export function setDownbeatHere() {
  const a = app.analysis?.effective
  if (!a) return
  const g = new Grid(a)
  const i = g.nearestBeat(app.position)
  override({ downbeat_offset: ((i % g.perBar) + g.perBar) % g.perBar })
}

export function setSegmentKey(startBar: number, key: Key) {
  const a = app.analysis?.effective
  if (!a) return
  const segs = a.key_segments.map((s) => ({ start_bar: s.start_bar, end_bar: s.end_bar,
    key: s.start_bar === startBar ? keyToBackend(key) : s.key }))
  override({ key_segments: segs })
}

export function moveSegmentBoundary(index: number, bar: number) {
  const a = app.analysis?.effective
  if (!a || index <= 0 || index >= a.key_segments.length) return
  const segs = a.key_segments.map((s) => ({ start_bar: s.start_bar, end_bar: s.end_bar, key: s.key }))
  const lo = segs[index - 1].start_bar + 1, hi = segs[index].end_bar - 1
  const b = Math.max(lo, Math.min(hi, Math.round(bar)))
  segs[index - 1].end_bar = b
  segs[index].start_bar = b
  override({ key_segments: segs })
}

export const resetAnalysisOverrides = () =>
  override({ bpm: null, downbeat_offset: null, key_segments: null, global_key: null })

export async function reanalyze() {
  if (!app.project) return
  try {
    await api.reanalyze(app.project.id)
    if (app.analysis) app.analysis.status = 'queued'
  } catch (e: any) { app.error = e.message }
}

// ---------------------------------------------------------------- export

export async function exportMix() {
  if (!app.project) return
  const n = native()
  const name = `${app.project.name}.wav`
  const path = n ? await n.pick_save_path(name) : prompt('書き出し先のフルパス', name)
  if (!path) return
  try {
    const r = await api.exportMix(app.project.id, path)
    app.job = { id: r.job, kind: 'export', progress: 0, label: `書き出し中: ${path.split(/[\\/]/).pop()}` }
  } catch (e: any) { app.error = e.message }
}

// ---------------------------------------------------------------- boot

function localStorageGet(k: string) { try { return localStorage.getItem('stemdeck.' + k) } catch { return null } }
function localStorageSet(k: string, v: string) { try { localStorage.setItem('stemdeck.' + k, v) } catch { /* ignore */ } }

// ---------------------------------------------------------------- model manager

export async function refreshModelStatus() {
  try { app.modelStatus = await api.modelsStatus() } catch { /* shown elsewhere */ }
}

export async function downloadModel(id: string) {
  try {
    const { job } = await api.downloadModel(id)
    app.downloads[id] = { job, progress: 0 }
  } catch (e: any) { app.error = `ダウンロードを始められませんでした: ${e.message}` }
}

export function cancelDownload(id: string) {
  const d = app.downloads[id]
  if (d) api.cancelJob(d.job).catch(() => {})
}

export async function deleteModel(id: string) {
  try {
    await api.deleteModel(id)
    await refreshModelStatus()
  } catch (e: any) { app.error = `削除できませんでした: ${e.message}` }
}

function onDownloadEvent(e: Extract<ServerEvent, { type: 'job' }>) {
  const id = e.model!
  if (e.state === 'running') app.downloads[id] = { job: e.id, progress: e.progress ?? 0 }
  else if (e.state === 'queued') app.downloads[id] ??= { job: e.id, progress: 0 }
  else {
    delete app.downloads[id]
    if (e.state === 'error') app.error = `ダウンロードに失敗しました: ${e.error}`
    refreshModelStatus()
  }
}

export async function loadSettings() {
  try {
    const [s, models] = await Promise.all([api.getSettings(), api.models()])
    refreshModelStatus()
    app.settings = s.settings
    app.models = models
    engine?.setQuality(s.settings.realtime_quality)
  } catch (e: any) { app.error = e.message }
}

export async function setSetting<K extends keyof Settings>(key: K, value: Settings[K]) {
  if (!app.settings) return
  const prev = app.settings[key]
  app.settings[key] = value
  try {
    app.settings = (await api.updateSettings({ [key]: value } as Partial<Settings>)).settings
    if (key === 'realtime_quality') engine?.setQuality(value as Settings['realtime_quality'])
    if (key === 'hq_playback') refreshHQ()
  } catch (e: any) {
    app.settings[key] = prev
    app.error = `設定を保存できませんでした: ${e.message}`
  }
}

/** Model preselected in the import dialog. */
export function defaultModelId(): string | null {
  const want = app.settings?.default_model
  return app.models.find((m) => m.id === want)?.id ?? app.models[0]?.id ?? null
}

export async function boot() {
  connectEvents(onEvent)
  app.rulerBars = localStorageGet('rulerBars') !== '0'
  app.snap = localStorageGet('snap') !== '0'
  await loadSettings()
  await refreshRecent()
  const last = localStorageGet('lastProject')
  if (last && app.recent.some((p) => p.id === last && p.status === 'ready')) openProject(last)
}

export function setPref(k: 'rulerBars' | 'snap', v: boolean) {
  app[k] = v
  localStorageSet(k, v ? '1' : '0')
}
