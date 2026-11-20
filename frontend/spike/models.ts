// Listening comparison for scripts/model_bench.py output. Not product UI.
type Row = { id: string; label: string; stems: string[]; separate_s: number; realtime_x: number
  peak_vram_gib: number; load_s: number; lengths_ok: boolean; residual_db: number }
type Manifest = { song: string; excerpt: [number, number]; mix: string; models: Row[] }

const STEMS = ['vocals', 'drums', 'bass', 'guitar', 'piano', 'other']
const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T
const ctx = new AudioContext()
const cache = new Map<string, Promise<AudioBuffer>>()
const load = (url: string) => {
  if (!cache.has(url)) cache.set(url, fetch(url).then((r) => r.arrayBuffer()).then((b) => ctx.decodeAudioData(b)))
  return cache.get(url)!
}

let m: Manifest
let model = 'mix'
let stem = 'vocals'
let src: AudioBufferSourceNode | null = null
let startedAt = 0 // ctx time at position 0
let pausedPos = 0
const playing = () => src !== null
const position = () => (playing() ? ctx.currentTime - startedAt : pausedPos)

function urlFor(mid: string, s: string) {
  return mid === 'mix' ? './models/' + m.mix : `./models/${mid}/${s}.wav`
}

async function startAt(pos: number) {
  const buf = await load(urlFor(model, stem))
  stopSrc()
  pos = Math.max(0, Math.min(pos, buf.duration - 0.01))
  const s = new AudioBufferSourceNode(ctx, { buffer: buf })
  s.connect(ctx.destination)
  s.start(0, pos)
  startedAt = ctx.currentTime - pos
  s.onended = () => { if (src === s) { pausedPos = 0; src = null; render() } }
  src = s
  render()
}
function stopSrc() {
  if (src) { const s = src; src = null; s.onended = null; s.stop() }
}
async function select(mid: string, s: string) {
  model = mid
  stem = s
  if (playing()) await startAt(position())
  render()
}
async function toggle() {
  await ctx.resume()
  if (playing()) { pausedPos = position(); stopSrc(); render() } else await startAt(pausedPos)
}

function render() {
  const label = model === 'mix' ? '原曲' : m.models.find((r) => r.id === model)!.label
  $('now').textContent = `${playing() ? '▶' : '❚❚'} ${label} / ${model === 'mix' ? 'mix' : stem}`
  document.querySelectorAll<HTMLButtonElement>('#grid button').forEach((b) => {
    b.classList.toggle('on', b.dataset.model === model && (model === 'mix' || b.dataset.stem === stem))
  })
}

function build() {
  $('info').textContent = `${m.song} の ${m.excerpt[0]}〜${m.excerpt[1]} 秒`
  const t = $('metrics')
  t.innerHTML = '<tr><th>モデル</th><th>分離時間</th><th>実時間比</th><th>VRAM ピーク</th><th>ロード</th><th>長さ一致</th><th>残差 (mix − Σstems)</th></tr>' +
    m.models.map((r) => `<tr><td>${r.label}</td><td>${r.separate_s} s</td><td>×${r.realtime_x}</td><td>${r.peak_vram_gib} GiB</td><td>${r.load_s} s</td><td>${r.lengths_ok ? 'OK' : 'NG'}</td><td>${r.residual_db} dB</td></tr>`).join('')

  const g = $('grid')
  g.style.gridTemplateColumns = `200px repeat(${STEMS.length}, 1fr)`
  g.innerHTML = '<div></div>' + STEMS.map((s) => `<div class="hdr">${s}</div>`).join('')
  const mixRow = `<div class="rowhdr">原曲</div><button data-model="mix" style="grid-column: span ${STEMS.length}">mix</button>`
  g.innerHTML += mixRow
  m.models.forEach((r, i) => {
    g.innerHTML += `<div class="rowhdr">${i + 1}. ${r.label}</div>` + STEMS.map((s) =>
      r.stems.includes(s) ? `<button data-model="${r.id}" data-stem="${s}">${s}</button>` : '<div></div>').join('')
  })
  g.querySelectorAll<HTMLButtonElement>('button').forEach((b) => {
    b.onclick = async () => { await ctx.resume(); await select(b.dataset.model!, b.dataset.stem ?? stem); if (!playing()) await startAt(pausedPos) }
  })
  $<HTMLInputElement>('pos').max = String(m.excerpt[1] - m.excerpt[0])
  // preload everything so switching is instant
  load(urlFor('mix', ''))
  m.models.forEach((r) => r.stems.forEach((s) => load(urlFor(r.id, s))))
  render()
}

$('play').onclick = toggle
$<HTMLInputElement>('pos').oninput = async (e) => {
  const v = +(e.target as HTMLInputElement).value
  if (playing()) await startAt(v); else pausedPos = v
}
setInterval(() => { if (playing()) $<HTMLInputElement>('pos').value = String(position()) }, 100)
document.addEventListener('keydown', async (e) => {
  if (e.code === 'Space') { e.preventDefault(); await toggle() }
  else if (/^Digit[1-9]$/.test(e.code)) {
    const r = m.models[+e.code.slice(5) - 1]
    if (r) await select(r.id, r.stems.includes(stem) ? stem : r.stems[0])
  } else if (e.code === 'ArrowUp' || e.code === 'ArrowDown') {
    e.preventDefault()
    const avail = model === 'mix' ? STEMS : m.models.find((r) => r.id === model)!.stems
    const i = avail.indexOf(stem)
    await select(model, avail[(i + (e.code === 'ArrowUp' ? avail.length - 1 : 1)) % avail.length])
  } else if (e.code === 'ArrowLeft' || e.code === 'ArrowRight') {
    const p = position() + (e.code === 'ArrowLeft' ? -5 : 5)
    if (playing()) await startAt(p); else pausedPos = Math.max(0, p)
  }
})

m = await (await fetch('./models/manifest.json')).json()
build()
