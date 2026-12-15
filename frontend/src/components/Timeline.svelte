<script lang="ts">
  import { onMount } from 'svelte'
  import {
    app, grid, hqStatus, loopSeconds, modelLabel, moveSegmentBoundary, seek, setLoopPoint, setLoopRange, setPref, setSegmentKey, setStem,
  } from '../lib/store.svelte'
  import { HQ_CHUNK_SECONDS } from '../audio/engine'
  import { ALL_KEYS, Grid, keyLabel, parseKey, transpose, type Key } from '../lib/music'

  const RULER_H = 26
  const KEY_H = 22
  const TOP = RULER_H + KEY_H

  const COLORS: Record<string, string> = {
    vocals: '#afa9ec', drums: '#f0997b', bass: '#5dcaa5', other: '#ed93b1', guitar: '#efc070', piano: '#85b7eb',
  }
  const LABELS: Record<string, string> = {
    vocals: 'Vocals', drums: 'Drums', bass: 'Bass', other: 'Other', guitar: 'Guitar', piano: 'Piano',
  }

  let wrap: HTMLDivElement
  let canvas: HTMLCanvasElement
  let width = $state(800)
  let height = $state(400)

  // view window on the source timeline (seconds)
  let viewStart = $state(0)
  let viewSpan = $state(0)

  const p = $derived(app.project)
  const stems = $derived(p?.stems ?? [])
  const rowH = $derived(stems.length ? Math.max(44, Math.min(120, Math.floor((height - TOP) / stems.length))) : 64)

  $effect(() => {
    // reset the view when a different project (duration) is loaded
    if (app.duration) { viewStart = 0; viewSpan = app.duration }
  })

  const xToT = (x: number) => viewStart + (x / width) * viewSpan
  const tToX = (t: number) => ((t - viewStart) / viewSpan) * width

  // ---------------------------------------------------------------- drawing
  function draw() {
    const g2 = canvas?.getContext('2d')
    if (!g2 || !viewSpan) return
    const dpr = devicePixelRatio || 1
    const W = Math.round(width * dpr), H = Math.round(height * dpr)
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H }
    const c = g2
    c.setTransform(dpr, 0, 0, dpr, 0, 0)
    c.clearRect(0, 0, width, height)
    c.fillStyle = '#131417'
    c.fillRect(0, TOP, width, height - TOP)

    const gr = grid()
    const loop = dragLoop ?? loopSeconds()

    // beat / bar grid behind the lanes
    if (gr) drawGrid(c, gr)

    // loop region
    if (loop.end > loop.start) {
      const x0 = tToX(loop.start), x1 = tToX(loop.end)
      c.fillStyle = loop.enabled ? 'rgba(143,135,234,0.16)' : 'rgba(255,255,255,0.035)'
      c.fillRect(x0, TOP, x1 - x0, height - TOP)
    }

    // waveforms
    const peaks = app.peaks
    const anySolo = stems.some((s) => p?.mixer.stems[s]?.solo)
    stems.forEach((name, i) => {
      const y = TOP + i * rowH
      c.fillStyle = '#222328'
      c.fillRect(0, y + rowH - 1, width, 1)
      const data = peaks?.stems[name]
      if (!data || !peaks) return
      const m = p!.mixer.stems[name]
      const audible = !m.mute && (!anySolo || m.solo)
      const pps = peaks.sample_rate / peaks.samples_per_peak // peaks per second
      const n = data.length / 2
      const mid = y + rowH / 2
      const amp = rowH * 0.46
      c.fillStyle = COLORS[name] ?? '#bbb'
      const base = audible ? 0.92 : 0.28
      // HQ playback: chunks whose HQ audio has not arrived yet are drawn dim
      const hq = hqStatus(name)
      const ready = hq?.needed ? hq.ready : null
      let alpha = -1
      for (let x = 0; x < width; x++) {
        const t = xToT(x)
        const want = ready && !ready.has(Math.floor(t / HQ_CHUNK_SECONDS)) ? base * 0.32 : base
        if (want !== alpha) { alpha = want; c.globalAlpha = alpha }
        const a = Math.floor(t * pps), b = Math.max(a + 1, Math.floor(xToT(x + 1) * pps))
        if (b <= 0 || a >= n) continue
        let lo = 0, hi = 0
        for (let k = Math.max(0, a); k < Math.min(n, b); k++) {
          const mn = data[2 * k], mx = data[2 * k + 1]
          if (mn < lo) lo = mn
          if (mx > hi) hi = mx
        }
        const top = mid - hi * amp, bot = mid - lo * amp
        c.fillRect(x, top, 1, Math.max(1, bot - top))
      }
      c.globalAlpha = 1
    })

    // ruler + key lane backgrounds
    c.fillStyle = '#18191c'
    c.fillRect(0, 0, width, RULER_H)
    c.fillStyle = '#15161a'
    c.fillRect(0, RULER_H, width, KEY_H)
    c.fillStyle = '#26272c'
    c.fillRect(0, RULER_H - 1, width, 1)
    c.fillRect(0, TOP - 1, width, 1)
    drawRuler(c, gr)
    drawKeyLane(c, gr)

    // loop markers on the ruler
    if (loop.end > loop.start) {
      c.font = '10px system-ui'
      for (const [label, t] of [['A', loop.start], ['B', loop.end]] as const) {
        const x = tToX(t)
        c.fillStyle = loop.enabled ? '#8f87ea' : '#55565e'
        c.fillRect(x - (label === 'B' ? 12 : 0), 0, 12, 13)
        c.fillStyle = '#fff'
        c.fillText(label, x - (label === 'B' ? 9 : -3), 10)
        c.fillStyle = 'rgba(255,255,255,0.55)'
        c.fillRect(x, TOP, 1, height - TOP)
      }
    }

    // playhead
    const px = tToX(app.position)
    c.fillStyle = '#ffffff'
    c.fillRect(Math.round(px), 0, 1.5, height)
  }

  function drawGrid(c: CanvasRenderingContext2D, gr: Grid) {
    const pxPerBeat = (gr.period / viewSpan) * width
    const showBeats = pxPerBeat > 16
    // when zoomed out, draw only every 2nd / 4th / ... bar line
    const barStep = [1, 2, 4, 8, 16, 32].find((n) => n * pxPerBeat * gr.perBar >= 14) ?? 64
    const i0 = Math.floor(gr.beatAt(viewStart)) - 1, i1 = Math.ceil(gr.beatAt(viewStart + viewSpan)) + 1
    for (let i = i0; i <= i1; i++) {
      const rel = i - gr.offset
      const isBar = ((rel % gr.perBar) + gr.perBar) % gr.perBar === 0
      if (!isBar && !showBeats) continue
      if (isBar && (((gr.displayBar(Math.floor(rel / gr.perBar)) - 1) % barStep) + barStep) % barStep !== 0) continue
      const x = Math.round(tToX(gr.beatTime(i)))
      c.fillStyle = isBar ? 'rgba(255,255,255,0.10)' : 'rgba(255,255,255,0.04)'
      c.fillRect(x, TOP, 1, height - TOP)
    }
  }

  function drawRuler(c: CanvasRenderingContext2D, gr: Grid | null) {
    c.font = '10px system-ui'
    if (app.rulerBars && gr) {
      const barPx = (gr.period * gr.perBar / viewSpan) * width
      const every = [1, 2, 4, 8, 16, 32, 64].find((n) => n * barPx >= 44) ?? 128
      const b0 = gr.barAt(viewStart).bar - 1, b1 = gr.barAt(viewStart + viewSpan).bar + 1
      for (let b = b0; b <= b1; b++) {
        const x = Math.round(tToX(gr.barTime(b)))
        const n = gr.displayBar(b)
        const labelled = n >= 1 && (n - 1) % every === 0
        c.fillStyle = labelled ? '#55565e' : '#33343a'
        c.fillRect(x, labelled ? 12 : 18, 1, RULER_H)
        if (labelled) { c.fillStyle = '#8a8a93'; c.fillText(String(n), x + 3, 22) }
      }
    } else {
      const step = [0.5, 1, 2, 5, 10, 15, 30, 60, 120].find((s) => (s / viewSpan) * width >= 56) ?? 300
      for (let t = Math.floor(viewStart / step) * step; t <= viewStart + viewSpan; t += step) {
        const x = Math.round(tToX(t))
        c.fillStyle = '#55565e'
        c.fillRect(x, 12, 1, RULER_H)
        c.fillStyle = '#8a8a93'
        const m = Math.floor(t / 60), s = t - m * 60
        c.fillText(`${m}:${(step < 1 ? s.toFixed(1) : String(Math.round(s))).padStart(2, '0')}`, x + 3, 22)
      }
    }
  }

  function segments(): { i: number; start: number; end: number; key: Key | null; startBar: number }[] {
    const a = app.analysis?.effective
    if (!a || !a.key_segments.length) return []
    const gr = new Grid(a)
    const segs = a.key_segments.map((s, i) => ({
      i, startBar: s.start_bar,
      start: i === 0 ? 0 : gr.barTime(s.start_bar),
      end: i === a.key_segments.length - 1 ? app.duration : gr.barTime(s.end_bar),
      key: parseKey(s.key),
    }))
    if (dragBoundary) {
      const { index, bar } = dragBoundary
      segs[index - 1].end = gr.barTime(bar)
      segs[index].start = gr.barTime(bar)
    }
    return segs
  }

  function drawKeyLane(c: CanvasRenderingContext2D, gr: Grid | null) {
    c.font = '11px system-ui'
    if (!gr) {
      c.fillStyle = '#55565e'
      c.fillText(app.analysis?.status === 'error' ? '解析に失敗しました' : app.project ? '解析中…' : '', 8, RULER_H + 15)
      return
    }
    const semis = p?.key ?? 0
    for (const s of segments()) {
      const x0 = tToX(s.start), x1 = tToX(s.end)
      if (x1 < 0 || x0 > width) continue
      c.fillStyle = s.i % 2 ? '#1c1d24' : '#1f1e2b'
      c.fillRect(x0, RULER_H, x1 - x0, KEY_H - 1)
      if (s.i > 0) { c.fillStyle = '#8f87ea'; c.fillRect(Math.round(x0), RULER_H, 2, KEY_H - 1) }
      if (s.key) {
        const label = keyLabel(transpose(s.key, semis)) + (semis ? `  (${keyLabel(s.key)})` : '')
        c.fillStyle = '#c9c6f5'
        c.save()
        c.beginPath(); c.rect(x0, RULER_H, x1 - x0, KEY_H); c.clip()
        c.fillText(label, Math.max(x0, 0) + 6, RULER_H + 15)
        c.restore()
      }
    }
  }

  // ---------------------------------------------------------------- interaction
  let dragLoop: { enabled: boolean; start: number; end: number } | null = null
  let dragBoundary: { index: number; bar: number } | null = null
  let menu = $state<{ x: number; y: number; startBar: number; current: Key | null } | null>(null)

  function local(e: PointerEvent | MouseEvent) {
    const r = canvas.getBoundingClientRect()
    return { x: e.clientX - r.left, y: e.clientY - r.top }
  }

  function boundaryAt(x: number): number | null {
    for (const s of segments()) if (s.i > 0 && Math.abs(tToX(s.start) - x) < 5) return s.i
    return null
  }

  function pointerDown(e: PointerEvent) {
    if (!p || e.button !== 0) return
    menu = null
    const { x, y } = local(e)
    canvas.setPointerCapture(e.pointerId)
    const t0 = xToT(x)
    const snapOn = app.snap && !e.altKey
    let move: (ev: PointerEvent) => void
    let up: (ev: PointerEvent) => void

    if (y < RULER_H) {
      const l = loopSeconds()
      const nearA = l.end > l.start && Math.abs(tToX(l.start) - x) < 7
      const nearB = l.end > l.start && Math.abs(tToX(l.end) - x) < 7
      if (nearA || nearB) {
        const which = nearB && !nearA ? 'b' : nearA && !nearB ? 'a' : x > tToX(l.start) ? 'b' : 'a'
        move = (ev) => setLoopPoint(which, Math.max(0, Math.min(app.duration, xToT(local(ev).x))))
        up = () => {}
      } else {
        seek(t0, snapOn)
        move = (ev) => seek(xToT(local(ev).x), app.snap && !ev.altKey)
        up = () => {}
      }
    } else if (y < TOP) {
      const bi = boundaryAt(x)
      const gr = grid()
      if (bi === null || !gr) { seek(t0, snapOn); return }
      move = (ev) => {
        const pos = gr.barAt(xToT(local(ev).x))
        dragBoundary = { index: bi, bar: Math.round(pos.bar + (pos.beat + pos.frac) / gr.perBar) }
      }
      up = () => { if (dragBoundary) moveSegmentBoundary(dragBoundary.index, dragBoundary.bar); dragBoundary = null }
    } else {
      let dragging = false
      move = (ev) => {
        const lx = local(ev).x
        if (!dragging && Math.abs(lx - x) < 4) return
        dragging = true
        const g = grid()
        let a = t0, b = xToT(lx)
        if (app.snap && !ev.altKey && g) { a = g.snap(a); b = g.snap(b) }
        dragLoop = { enabled: true, start: Math.min(a, b), end: Math.max(a, b) }
      }
      up = (ev) => {
        if (dragging) setLoopRange(t0, xToT(local(ev).x))
        else seek(t0, snapOn)
        dragLoop = null
      }
    }
    const end = (ev: PointerEvent) => {
      canvas.removeEventListener('pointermove', move)
      canvas.removeEventListener('pointerup', end)
      up(ev)
    }
    canvas.addEventListener('pointermove', move)
    canvas.addEventListener('pointerup', end)
  }

  function hover(e: PointerEvent) {
    const { x, y } = local(e)
    const l = loopSeconds()
    const onMarker = y < RULER_H && l.end > l.start && (Math.abs(tToX(l.start) - x) < 7 || Math.abs(tToX(l.end) - x) < 7)
    const onBoundary = y >= RULER_H && y < TOP && boundaryAt(x) !== null
    canvas.style.cursor = onMarker || onBoundary ? 'ew-resize' : y < TOP ? 'pointer' : 'text'
  }

  function contextMenu(e: MouseEvent) {
    const { x, y } = local(e)
    if (y < RULER_H || y >= TOP) return
    e.preventDefault()
    const t = xToT(x)
    const seg = segments().find((s) => t >= s.start && t < s.end)
    if (!seg) return
    menu = { x: e.clientX, y: e.clientY, startBar: seg.startBar, current: seg.key }
  }

  function wheel(e: WheelEvent) {
    if (!viewSpan) return
    e.preventDefault()
    // Ctrl+wheel (and trackpad pinch, which arrives as ctrlKey) or ⌘+wheel on macOS.
    if (e.ctrlKey || e.metaKey) {
      const { x } = local(e)
      const anchor = xToT(x)
      const span = Math.max(2, Math.min(app.duration, viewSpan * Math.exp(e.deltaY * 0.0015)))
      viewStart = anchor - (x / width) * span
      viewSpan = span
    } else {
      viewStart += ((e.deltaX || e.deltaY) / width) * viewSpan
    }
    viewStart = Math.max(0, Math.min(app.duration - viewSpan, viewStart))
  }

  onMount(() => {
    const ro = new ResizeObserver(() => {
      width = wrap.clientWidth
      height = wrap.clientHeight
    })
    ro.observe(wrap)
    let raf = 0
    const loop = () => {
      // follow the playhead (page forward) while playing
      if (app.playing && viewSpan < app.duration) {
        const pos = app.position
        if (pos > viewStart + viewSpan * 0.97 || pos < viewStart) viewStart = Math.max(0, Math.min(app.duration - viewSpan, pos - viewSpan * 0.03))
      }
      draw()
      raf = requestAnimationFrame(loop)
    }
    raf = requestAnimationFrame(loop)
    const close = () => (menu = null)
    window.addEventListener('pointerdown', close)
    return () => { ro.disconnect(); cancelAnimationFrame(raf); window.removeEventListener('pointerdown', close) }
  })

  const db = (v: number) => (v <= -60 ? '-∞' : (v > 0 ? '+' : '') + v.toFixed(1))
</script>

<div class="tl" style:--rows={stems.length}>
  <div class="heads">
    <div class="h-ruler" style:height="{RULER_H}px">
      <span class="faint model" title={p ? modelLabel(p.model) : ''}>{p ? `${modelLabel(p.model)} · ${p.stem_count}ステム` : ''}</span>
      <span class="sp"></span>
      <button class="small" onclick={() => setPref('rulerBars', !app.rulerBars)} title="ルーラーの単位を切り替え">
        {app.rulerBars ? '小節' : '時間'}
      </button>
    </div>
    <div class="h-key" style:height="{KEY_H}px"><span class="faint">キー</span></div>
    {#each stems as name (name)}
      {@const m = p!.mixer.stems[name]}
      <div class="track" style:height="{rowH}px">
        <div class="row1">
          <span class="chip" style:background={COLORS[name] ?? '#bbb'}></span>
          <span class="name">{LABELS[name] ?? name}</span>
          {#if p!.stem_count === 6 && name === 'piano'}<span class="faint exp" title="ピアノの分離精度は低め">実験的</span>{/if}
          <span class="sp"></span>
          <button class="sm" class:solo={m.solo} onclick={() => setStem(name, { solo: !m.solo })} title="ソロ">S</button>
          <button class="sm" class:mute={m.mute} onclick={() => setStem(name, { mute: !m.mute })} title="ミュート">M</button>
        </div>
        <div class="row2">
          <input type="range" min="-30" max="6" step="0.5" value={m.gain_db} aria-label="{LABELS[name] ?? name}の音量"
            oninput={(e) => setStem(name, { gain_db: +(e.currentTarget as HTMLInputElement).value })}
            ondblclick={() => setStem(name, { gain_db: 0 })} title="ダブルクリックで 0 dB" />
          <span class="mono db">{db(m.gain_db)}</span>
          <button class="small follow" class:on={m.key_follow} onclick={() => setStem(name, { key_follow: !m.key_follow })}
            title="キー変更に追従するか（テンポは常に追従）">{m.key_follow ? 'キー追従' : 'キー固定'}</button>
        </div>
      </div>
    {/each}
  </div>
  <div class="lanes" bind:this={wrap}>
    <canvas bind:this={canvas} style:width="{width}px" style:height="{height}px"
      onpointerdown={pointerDown} onpointermove={hover} oncontextmenu={contextMenu} onwheel={wheel}></canvas>
  </div>
</div>

{#if menu}
  <div class="menu" style:left="{menu.x}px" style:top="{menu.y}px" role="menu" tabindex="-1"
    onpointerdown={(e) => e.stopPropagation()}>
    <div class="mh faint">この区間の調（移調前）</div>
    <div class="keys">
      {#each ALL_KEYS as k}
        <button class="small" class:on={menu.current?.pc === k.pc && menu.current?.minor === k.minor}
          onclick={() => { setSegmentKey(menu!.startBar, k); menu = null }}>{keyLabel(k)}</button>
      {/each}
    </div>
  </div>
{/if}

<style>
  .tl { flex: 1; min-height: 0; display: grid; grid-template-columns: var(--head-w) minmax(0, 1fr); }
  .heads { background: var(--bg-2); border-right: 1px solid var(--line); overflow: hidden; }
  .h-ruler, .h-key { display: flex; align-items: center; gap: 6px; padding: 0 8px; border-bottom: 1px solid var(--line); font-size: 11px; }
  .sp { flex: 1; }
  .model { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .track { display: flex; flex-direction: column; justify-content: center; gap: 6px; padding: 0 8px; border-bottom: 1px solid #222328; }
  .row1, .row2 { display: flex; align-items: center; gap: 5px; }
  .chip { width: 4px; height: 16px; border-radius: 2px; }
  .name { font-weight: 500; color: #eee; }
  .exp { font-size: 10px; }
  .sm { height: 18px; min-width: 20px; padding: 0; font-size: 10px; color: #aaa; }
  .sm.solo { background: var(--solo-bg); border-color: var(--solo); color: #fff3d0; }
  .sm.mute { background: var(--mute-bg); border-color: var(--mute); color: #ffd9d9; }
  .row2 input { flex: 1; min-width: 0; }
  .db { width: 30px; text-align: right; font-size: 10px; color: var(--text-2); }
  .follow { width: 56px; }
  .lanes { position: relative; min-width: 0; overflow: hidden; }
  canvas { display: block; touch-action: none; }
  .menu {
    position: fixed; z-index: 20; padding: 8px; background: var(--bg-3); border: 1px solid var(--line-2);
    border-radius: 6px; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
  }
  .mh { font-size: 11px; margin-bottom: 6px; }
  .keys { display: grid; grid-template-columns: repeat(6, 44px); gap: 3px; }
</style>
