<script lang="ts">
  import { onMount } from 'svelte'
  import {
    app, chooseAudio, clearLoop, doubleBpm, exportMix, halveBpm, openProject, reanalyze, refreshRecent,
    resetAnalysisOverrides, resetBpm, setDownbeatHere, setKey, setPref, setTempo, toggleLoop,
  } from '../lib/store.svelte'
  import { MOD } from '../lib/api'

  let { pickFile }: { pickFile: () => Promise<File | null> } = $props()

  type Item = { label: string; key?: string; run?: () => void; disabled?: boolean; check?: boolean } | 'sep'
  type Menu = { id: string; label: string; items: () => Item[] }

  const has = () => !!app.project
  const analysed = () => !!app.analysis?.effective

  const menus: Menu[] = [
    { id: 'file', label: 'ファイル', items: () => [
      { label: '音声ファイルを開いて分離…', key: `${MOD}O`, run: () => chooseAudio(pickFile) },
      'sep',
      ...(app.recent.length
        ? app.recent.slice(0, 10).map((r) => ({
            label: `${r.name}  (${r.stem_count}ステム${r.status !== 'ready' ? '・' + r.status : ''})`,
            run: () => openProject(r.id), disabled: r.status !== 'ready', check: r.id === app.project?.id,
          }))
        : [{ label: '最近のプロジェクトはありません', disabled: true }]),
      'sep',
      { label: 'ミックスを WAV で書き出し…', key: `${MOD}E`, run: exportMix, disabled: !has() },
    ] },
    { id: 'edit', label: '編集', items: () => [
      { label: 'ループの ON/OFF', key: 'L', run: toggleLoop, disabled: !has() },
      { label: 'ループ区間をクリア', run: clearLoop, disabled: !has() },
      'sep',
      { label: 'キーを元に戻す', run: () => setKey(0), disabled: !has() },
      { label: 'テンポを元に戻す', run: () => setTempo(1), disabled: !has() },
      'sep',
      { label: '設定…', key: `${MOD},`, run: () => (app.dialog = 'settings') },
    ] },
    { id: 'view', label: '表示', items: () => [
      { label: 'ルーラーを小節で表示', run: () => setPref('rulerBars', true), check: app.rulerBars },
      { label: 'ルーラーを時間で表示', run: () => setPref('rulerBars', false), check: !app.rulerBars },
      'sep',
      { label: '拍にスナップ', run: () => setPref('snap', !app.snap), check: app.snap },
    ] },
    { id: 'analysis', label: '解析', items: () => [
      { label: '分離モデル・ステム数を変更…', run: () => (app.dialog = 'reseparate'),
        disabled: !has() || !!app.project?.reseparating || app.job?.kind === 'reseparate' },
      'sep',
      { label: '再生位置を1拍目にする', run: setDownbeatHere, disabled: !analysed() },
      { label: 'BPM を倍に補正', run: doubleBpm, disabled: !analysed() },
      { label: 'BPM を半分に補正', run: halveBpm, disabled: !analysed() },
      { label: 'BPM の補正を戻す', run: resetBpm, disabled: !analysed() },
      'sep',
      { label: 'すべての補正を取り消す', run: resetAnalysisOverrides, disabled: !analysed() },
      { label: '再解析', run: reanalyze, disabled: !has() },
    ] },
    { id: 'help', label: 'ヘルプ', items: () => [
      { label: 'キーボードショートカット', run: () => (app.dialog = 'shortcuts') },
    ] },
  ]

  let open = $state<string | null>(null)

  function choose(item: Item) {
    if (item === 'sep' || item.disabled) return
    open = null
    item.run?.()
  }

  onMount(() => {
    const close = (e: PointerEvent) => { if (!(e.target as HTMLElement).closest('.menubar')) open = null }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') open = null }
    window.addEventListener('pointerdown', close)
    window.addEventListener('keydown', esc)
    return () => { window.removeEventListener('pointerdown', close); window.removeEventListener('keydown', esc) }
  })
</script>

<nav class="menubar">
  {#each menus as m (m.id)}
    <div class="top">
      <button class="ghost" class:open={open === m.id}
        onclick={() => { open = open === m.id ? null : m.id; if (open === 'file') refreshRecent() }}
        onpointerenter={() => { if (open && open !== m.id) open = m.id }}>{m.label}</button>
      {#if open === m.id}
        <div class="drop" role="menu">
          {#each m.items() as item}
            {#if item === 'sep'}<div class="sep"></div>
            {:else}
              <button class="item ghost" disabled={item.disabled} onclick={() => choose(item)} role="menuitem">
                <span class="ck">{item.check ? '✓' : ''}</span>
                <span class="lab">{item.label}</span>
                {#if item.key}<span class="kb faint">{item.key}</span>{/if}
              </button>
            {/if}
          {/each}
        </div>
      {/if}
    </div>
  {/each}
  <span class="title faint">{app.project ? `StemDeck — ${app.project.name}` : 'StemDeck'}</span>
</nav>

<style>
  .menubar { display: flex; align-items: center; gap: 2px; padding: 2px 6px; background: #101114; border-bottom: 1px solid var(--line); }
  .top { position: relative; }
  .top > button { height: 22px; color: var(--text-2); padding: 0 9px; white-space: nowrap; }
  .top > button.open, .top > button:hover { color: #fff; background: var(--bg-3); }
  .drop {
    position: absolute; top: 24px; left: 0; z-index: 30; min-width: 250px; padding: 4px;
    background: var(--bg-3); border: 1px solid var(--line-2); border-radius: 6px; box-shadow: 0 10px 28px rgba(0,0,0,.55);
  }
  .item { width: 100%; justify-content: flex-start; height: 26px; padding: 0 8px; gap: 6px; }
  .item:hover:not(:disabled) { background: var(--accent-bg); }
  .item:disabled { color: var(--text-3); cursor: default; }
  .ck { width: 12px; color: var(--accent); }
  .lab { flex: 1; text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 360px; }
  .kb { font-size: 11px; margin-left: 16px; }
  .sep { height: 1px; margin: 4px 2px; background: var(--line-2); }
  .title { margin-left: auto; padding-right: 6px; font-size: 11px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
</style>
