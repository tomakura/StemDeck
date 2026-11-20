<script lang="ts">
  import DragNumber from './DragNumber.svelte'
  import Icon from './Icon.svelte'
  import {
    app, doubleBpm, grid, halveBpm, keyAt, loopSeconds, originalBpm, setBpm, setKey, setLoopPoint,
    setMaster, setPref, setTempo, togglePlay, toggleLoop, toStart, transposedKeyAt,
  } from '../lib/store.svelte'
  import { formatTime, keyLabel } from '../lib/music'

  const p = $derived(app.project)
  const g = $derived(grid())
  const orig = $derived(originalBpm())
  const loop = $derived(loopSeconds())
  const kOrig = $derived(keyAt(app.position))
  const kNow = $derived(transposedKeyAt(app.position))
  const bpmNow = $derived(orig && p ? Math.round(orig * p.tempo * 10) / 10 : null)

  // tap tempo: average interval of the last taps within 2 s of each other
  let taps: number[] = []
  function tap() {
    const now = performance.now()
    taps = taps.filter((t) => now - t < 2000 * Math.max(1, taps.length)).slice(-7)
    if (taps.length && now - taps[taps.length - 1] > 2000) taps = []
    taps.push(now)
    if (taps.length >= 4) {
      const iv = (taps[taps.length - 1] - taps[0]) / (taps.length - 1)
      setBpm(Math.round(60000 / iv))
    }
  }

  const meterDb = $derived(app.peak > 0 ? 20 * Math.log10(app.peak) : -60)
</script>

<div class="transport">
  <button onclick={togglePlay} aria-label={app.playing ? '一時停止' : '再生'} title="再生 / 一時停止 (Space)" disabled={!p}>
    <Icon name={app.playing ? 'pause' : 'play'} />
  </button>
  <button onclick={toStart} aria-label="先頭へ" title="先頭へ (Home)" disabled={!p}><Icon name="start" /></button>

  <div class="clock mono" title="小節.拍.16分 / 分:秒">
    <span>{g ? g.format(app.position) : '—'}</span>
    <small>{formatTime(app.position)}</small>
  </div>

  <div class="grp">
    <button class:on={loop.enabled} onclick={toggleLoop} title="ループ (L)" aria-label="ループ" disabled={!p}><Icon name="loop" /></button>
    <button onclick={() => setLoopPoint('a')} title="今の位置をループ開始に (A)" disabled={!p}>A</button>
    <button onclick={() => setLoopPoint('b')} title="今の位置をループ終了に (B)" disabled={!p}>B</button>
    <button class:on={app.snap} onclick={() => setPref('snap', !app.snap)} title="拍にスナップ（Alt で一時解除）" aria-label="拍スナップ"><Icon name="magnet" /></button>
  </div>

  <div class="grp">
    <span class="lbl">キー</span>
    {#if kOrig}<span class="orig mono">{keyLabel(kOrig)} →</span>{/if}
    <button onclick={() => setKey((p?.key ?? 0) - 1)} disabled={!p} title="半音下げる (↓)">−</button>
    <span class="val mono" ondblclick={() => setKey(0)} role="button" tabindex="-1" title="ダブルクリックで元のキー">
      {kNow ? keyLabel(kNow) : ''}{p ? ` ${p.key > 0 ? '+' : ''}${p.key}` : ''}
    </span>
    <button onclick={() => setKey((p?.key ?? 0) + 1)} disabled={!p} title="半音上げる (↑)">＋</button>
  </div>

  <div class="grp">
    {#if orig && bpmNow !== null}
      <span class="lbl">BPM</span>
      <span class="orig mono">{orig.toFixed(orig % 1 ? 1 : 0)} →</span>
      <DragNumber value={bpmNow} min={Math.ceil(orig * 0.5)} max={Math.floor(orig * 1.5)} step={1} pxPerStep={3}
        format={(v) => v.toFixed(v % 1 ? 1 : 0)} onchange={setBpm} onreset={() => setTempo(1)}
        title="左右にドラッグ / ホイール / ダブルクリックで元のテンポ" />
      <button class="small" onclick={halveBpm} title="解析結果を半分に補正">÷2</button>
      <button class="small" onclick={doubleBpm} title="解析結果を倍に補正">×2</button>
      <button class="small" onclick={tap} title="4回以上叩くと今のテンポに合わせる">Tap</button>
    {:else}
      <span class="lbl">テンポ</span>
      <DragNumber value={Math.round((p?.tempo ?? 1) * 100)} min={50} max={150} pxPerStep={3}
        format={(v) => v + '%'} onchange={(v) => setTempo(v / 100)} onreset={() => setTempo(1)} />
      {#if p && app.analysis?.status !== 'ready'}<span class="faint">解析中…</span>{/if}
    {/if}
  </div>

  <div class="spacer"></div>

  <span class="lbl">マスター</span>
  <input type="range" min="-30" max="6" step="0.5" value={p?.mixer.master_db ?? 0} disabled={!p}
    oninput={(e) => setMaster(+(e.currentTarget as HTMLInputElement).value)}
    ondblclick={() => setMaster(0)} style="width: 90px" aria-label="マスター音量" title="ダブルクリックで 0 dB" />
  <span class="mono db">{(p?.mixer.master_db ?? 0).toFixed(1)}</span>
  <div class="meter" title="出力ピーク">
    <div class="fill" style:height="{Math.max(0, (meterDb + 48) / 48) * 100}%" class:hot={meterDb > -3}></div>
    {#if app.clip}<div class="clip"></div>{/if}
  </div>
</div>

<style>
  .transport {
    display: flex; align-items: center; gap: 8px; padding: 7px 10px;
    background: var(--bg-2); border-bottom: 1px solid var(--line); flex-wrap: wrap;
  }
  .clock {
    min-width: 92px; padding: 2px 9px; border-radius: var(--radius); text-align: right;
    background: var(--bg-0); border: 1px solid var(--line); color: #9fe1cb; font-size: 15px; line-height: 1.15;
  }
  .clock small { display: block; font-size: 10px; color: #5d8c7c; }
  .grp {
    display: flex; align-items: center; gap: 3px; padding: 2px 4px;
    background: #141518; border: 1px solid #2c2d33; border-radius: 6px;
  }
  .lbl { color: var(--text-3); font-size: 11px; margin: 0 3px; }
  .orig { color: var(--text-3); font-size: 11px; }
  .val { min-width: 62px; text-align: center; color: #fff; padding: 3px 4px; background: var(--bg-2); border-radius: 4px; }
  .spacer { flex: 1; }
  .db { width: 34px; text-align: right; color: var(--text-2); font-size: 11px; }
  .meter { position: relative; width: 8px; height: 26px; background: var(--bg-0); border-radius: 2px; overflow: hidden; }
  .fill { position: absolute; left: 1px; right: 1px; bottom: 0; background: var(--ok); }
  .fill.hot { background: var(--warn); }
  .clip { position: absolute; top: 0; left: 0; right: 0; height: 4px; background: var(--danger); }
</style>
