// Client for the local StemDeck API. The launcher passes ?token=…&port=… in
// the page URL; in --dev mode the page is served by Vite and the API lives on
// another port, so requests go to 127.0.0.1:<port> directly.

const params = new URLSearchParams(location.search)
const token = params.get('token') ?? ''
const port = params.get('port') ?? location.port
const base = `http://127.0.0.1:${port}`

export type StemMix = { gain_db: number; mute: boolean; solo: boolean; key_follow: boolean }
export type KeySegment = { start_bar: number; end_bar: number; key: string; confidence?: number }
export type Analysis = {
  bpm: number
  beats: number[]
  beats_per_bar: number
  downbeat_offset: number
  beat_confidence: number
  downbeat_confidence: number
  key_segments: KeySegment[]
  global_key: { key: string; confidence: number } | null
}
export type Project = {
  id: string
  name: string
  status: 'separating' | 'ready' | 'error' | 'cancelled'
  error: string | null
  stem_count: number
  model: string
  sample_rate: number | null
  length: number | null
  stems: string[]
  mixer: { stems: Record<string, StemMix>; master_db: number }
  key: number
  tempo: number
  loop: { enabled: boolean; start: number; end: number }
  analysis_status: string
  reseparating?: { model: string; job?: number } | null
}
export type ProjectSummary = Pick<Project, 'id' | 'name' | 'status' | 'stem_count' | 'length' | 'sample_rate'> & {
  updated: number
}
export type AnalysisView = {
  status: string | null
  error: string | null
  auto: Analysis | null
  overrides: Partial<Analysis> & { global_key?: string }
  effective: Analysis | null
}
export type Settings = {
  default_model: string | null
  key_sensitivity: 'off' | 'low' | 'normal'
  export_bit_depth: 16 | 24
  export_normalize: boolean
  realtime_quality: 'standard' | 'high'
  hq_playback: boolean
}
export type ModelInfo = { id: string; label: string; stems: string[]; size_mb?: number; note?: string }
export type ModelStatus = { downloaded: boolean; bytes: number; downloading?: number | null }

/** /api/separation/models ({id: {label, stems, ...}}, default first) -> list. */
function normalizeModels(raw: Record<string, Omit<ModelInfo, 'id'>>): ModelInfo[] {
  return Object.entries(raw).map(([id, m]) => ({ id, ...m }))
}

export type Peaks = { samples_per_peak: number; sample_rate: number; stems: Record<string, number[]> }

async function call<T>(method: string, path: string, body?: unknown, raw?: BodyInit): Promise<T> {
  const res = await fetch(base + path, {
    method,
    headers: { 'x-stemdeck-token': token, ...(body !== undefined ? { 'content-type': 'application/json' } : {}) },
    body: raw ?? (body !== undefined ? JSON.stringify(body) : undefined),
  })
  if (!res.ok) {
    let detail = res.statusText
    try { detail = (await res.json()).detail ?? detail } catch { /* not json */ }
    throw new Error(`${res.status}: ${detail}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  listProjects: () => call<ProjectSummary[]>('GET', '/api/projects'),
  getProject: (id: string) => call<Project>('GET', `/api/projects/${id}`),
  createFromPath: (path: string, m: ModelInfo) =>
    call<{ project: Project; job: number }>('POST', '/api/projects', { path, model: m.id }),
  upload: (file: File, m: ModelInfo) =>
    call<{ project: Project; job: number }>(
      'POST', `/api/projects/upload?filename=${encodeURIComponent(file.name)}&model=${encodeURIComponent(m.id)}`,
      undefined, file),
  modelsStatus: () => call<Record<string, ModelStatus>>('GET', '/api/models/status'),
  downloadModel: (id: string) => call<{ job: number }>('POST', `/api/models/${id}/download`),
  deleteModel: (id: string) => call<ModelStatus & { freed: number }>('DELETE', `/api/models/${id}`),
  reseparate: (id: string, m: ModelInfo) =>
    call<{ project: Project; job: number }>('POST', `/api/projects/${id}/separate`, { model: m.id }),
  models: async () =>
    normalizeModels(await call<Record<string, Omit<ModelInfo, 'id'>>>('GET', '/api/separation/models')),
  getSettings: () => call<{ settings: Settings; defaults: Settings }>('GET', '/api/settings'),
  updateSettings: (patch: Partial<Settings>) => call<{ settings: Settings; defaults: Settings }>('PATCH', '/api/settings', patch),
  updateProject: (id: string, patch: Partial<Pick<Project, 'name' | 'key' | 'tempo' | 'loop'>> & {
    mixer?: { stems?: Record<string, Partial<StemMix>>; master_db?: number }
  }) => call<Project>('PATCH', `/api/projects/${id}`, patch),
  deleteProject: (id: string) => call<{ ok: boolean }>('DELETE', `/api/projects/${id}`),
  peaks: (id: string) => call<Peaks>('GET', `/api/projects/${id}/peaks`),
  analysis: (id: string) => call<AnalysisView>('GET', `/api/projects/${id}/analysis`),
  setOverrides: (id: string, patch: Record<string, unknown>) =>
    call<AnalysisView>('PATCH', `/api/projects/${id}/analysis/overrides`, patch),
  reanalyze: (id: string) => call<{ job: number }>('POST', `/api/projects/${id}/analysis`),
  cancelJob: (job: number) => call<{ ok: boolean }>('POST', `/api/jobs/${job}/cancel`),
  exportMix: (id: string, path: string) => call<{ job: number }>('POST', `/api/projects/${id}/export`, { path }),
  requestHQ: (id: string, body: { version: number; tempo: number; semis: Record<string, number>; position: number }) =>
    call<{ job: number }>('POST', `/api/projects/${id}/hq`, body),
  cancelHQ: (id: string) => call<{ ok: boolean }>('DELETE', `/api/projects/${id}/hq`),
  /** Absolute URL (with token) for a path the server sent, e.g. an HQ chunk. */
  url: (path: string) => `${base}${path}${path.includes('?') ? '&' : '?'}token=${token}`,
  stemUrl: (id: string, name: string) => `${base}/api/projects/${id}/stems/${encodeURIComponent(name)}?token=${token}`,
}

export type ServerEvent =
  | { type: 'job'; id: number; kind: string; state: 'queued' | 'running' | 'done' | 'error' | 'cancelled'; progress?: number;
      project?: string; model?: string; phase?: 'download' | 'separate'; error?: string; result?: unknown }
  | { type: 'project'; id: string; status: string; error?: string; reseparated?: boolean }
  | { type: 'analysis'; id: string; status: string; error?: string }
  | { type: 'hq'; project: string; version: number; stem: string; index: number; src_start: number; src_end: number;
      out_start: number; out_len: number; url: string; progress: number }

/** Subscribe to server events; reconnects until the returned stop() is called. */
export function connectEvents(onEvent: (e: ServerEvent) => void): () => void {
  let ws: WebSocket | null = null
  let stopped = false
  const open = () => {
    ws = new WebSocket(`ws://127.0.0.1:${port}/ws?token=${encodeURIComponent(token)}`)
    ws.onmessage = (m) => onEvent(JSON.parse(m.data))
    ws.onclose = () => { if (!stopped) setTimeout(open, 1000) }
  }
  open()
  return () => { stopped = true; ws?.close() }
}

// Native dialogs exist only inside the pywebview window.
type PyApi = { pick_audio_file(): Promise<string | null>; pick_save_path(name: string): Promise<string | null> }
export const native = (): PyApi | null => (window as unknown as { pywebview?: { api?: PyApi } }).pywebview?.api ?? null

// Shortcut labels: ⌘ / ⌥ on macOS, Ctrl / Alt elsewhere (handlers accept both).
export const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)
export const MOD = isMac ? '⌘' : 'Ctrl+'
export const ALT = isMac ? '⌥' : 'Alt+'
