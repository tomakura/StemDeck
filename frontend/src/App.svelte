<script lang="ts">
  import { onMount } from 'svelte'
  import MenuBar from './components/MenuBar.svelte'
  import Overlays from './components/Overlays.svelte'
  import Timeline from './components/Timeline.svelte'
  import Transport from './components/Transport.svelte'
  import Icon from './components/Icon.svelte'
  import {
    app, boot, chooseAudio, exportMix, frame, grid, seek, setKey, setLoopPoint, togglePlay, toggleLoop, toStart,
  } from './lib/store.svelte'

  let fileInput: HTMLInputElement
  let resolvePick: ((f: File | null) => void) | null = null

  /** Browser fallback for the native open dialog. */
  function pickFile(): Promise<File | null> {
    return new Promise((resolve) => {
      resolvePick = resolve
      fileInput.value = ''
      fileInput.click()
    })
  }

  function onKey(e: KeyboardEvent) {
    const el = e.target as HTMLElement
    if (el.closest('input[type=text], textarea, [role=dialog]')) return
    const ctrl = e.ctrlKey || e.metaKey
    if (ctrl && e.key.toLowerCase() === 'o') { e.preventDefault(); chooseAudio(pickFile); return }
    if (ctrl && e.key.toLowerCase() === 'e') { e.preventDefault(); exportMix(); return }
    if (ctrl && e.key === ',') { e.preventDefault(); app.dialog = 'settings'; return }
    if (ctrl || e.altKey || !app.project) return
    const g = grid()
    const step = (dir: number) => {
      if (!g) return seek(app.position + dir * (e.shiftKey ? 2 : 0.5), false)
      const n = e.shiftKey ? g.perBar : 1
      seek(g.beatTime(Math.round(g.beatAt(app.position)) + dir * n), false)
    }
    switch (e.key) {
      case ' ': e.preventDefault(); togglePlay(); break
      case 'Home': e.preventDefault(); toStart(); break
      case 'l': case 'L': toggleLoop(); break
      case 'a': case 'A': setLoopPoint('a'); break
      case 'b': case 'B': setLoopPoint('b'); break
      case 'ArrowUp': e.preventDefault(); setKey(app.project.key + 1); break
      case 'ArrowDown': e.preventDefault(); setKey(app.project.key - 1); break
      case 'ArrowLeft': e.preventDefault(); step(-1); break
      case 'ArrowRight': e.preventDefault(); step(1); break
    }
  }

  let dragOver = $state(false)
  function onDrop(e: DragEvent) {
    e.preventDefault()
    dragOver = false
    const f = e.dataTransfer?.files?.[0]
    if (f) {
      app.pendingImport = { file: f, name: f.name }
      app.dialog = 'import'
    }
  }

  onMount(() => {
    boot()
    let raf = 0
    const tick = () => { frame(); raf = requestAnimationFrame(tick) }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  })
</script>

<svelte:window onkeydown={onKey} />

<div class="app" role="application"
  ondragover={(e) => { e.preventDefault(); dragOver = true }}
  ondragleave={(e) => { if (e.target === e.currentTarget) dragOver = false }}
  ondrop={onDrop}>
  <MenuBar {pickFile} />
  <Transport />
  {#if app.project}
    <Timeline />
  {:else}
    <div class="empty">
      <div class="card">
        <h1>曲を読み込んでステムに分離</h1>
        <p class="muted">音声ファイルをこのウィンドウにドロップするか、ファイルメニューから開いてください。</p>
        <button class="on" onclick={() => chooseAudio(pickFile)}><Icon name="folder" /> 音声ファイルを開く…</button>
        {#if app.recent.some((r) => r.status === 'ready')}
          <p class="faint hint">最近のプロジェクトはファイルメニューから開けます</p>
        {/if}
      </div>
    </div>
  {/if}
  {#if dragOver}<div class="drop">ドロップしてステムに分離</div>{/if}
</div>

<input bind:this={fileInput} type="file" accept="audio/*,.wav,.mp3,.flac,.m4a,.aac,.ogg,.opus" hidden
  onchange={() => { resolvePick?.(fileInput.files?.[0] ?? null); resolvePick = null }} />

<Overlays />

<style>
  .app { height: 100%; display: flex; flex-direction: column; }
  .empty { flex: 1; display: grid; place-items: center; background: var(--bg-1); }
  .card { text-align: center; padding: 32px 40px; border: 1px dashed var(--line-2); border-radius: 12px; }
  h1 { margin: 0 0 8px; font-size: 16px; font-weight: 500; }
  .card p { margin: 0 0 16px; }
  .hint { margin-top: 14px !important; font-size: 11px; }
  .drop {
    position: fixed; inset: 8px; z-index: 50; display: grid; place-items: center; pointer-events: none;
    border: 2px dashed var(--accent); border-radius: 12px; background: rgba(59, 53, 112, 0.35); font-size: 15px;
  }
</style>
