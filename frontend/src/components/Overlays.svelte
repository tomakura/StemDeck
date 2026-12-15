<script lang="ts">
  // Modal dialogs (import options, shortcuts), the background-job bar, errors.
  import { app, cancelJob, defaultModelId, reseparate, startImport } from '../lib/store.svelte'
  import { ALT, MOD } from '../lib/api'
  import Icon from './Icon.svelte'
  import SettingsDialog from './SettingsDialog.svelte'

  const NAMES: Record<string, string> = { vocals: 'Vocals', drums: 'Drums', bass: 'Bass', other: 'Other', guitar: 'Guitar', piano: 'Piano' }
  let chosen = $state<string | null>(null)
  $effect(() => {
    if (app.dialog === 'import') chosen = defaultModelId()
    // preselect a different model than the current one
    if (app.dialog === 'reseparate') chosen = app.models.find((m) => m.id !== app.project?.model)?.id ?? null
  })
</script>

{#snippet modelList(current: string | undefined)}
  {#each app.models as m (m.id)}
    <label class="opt" class:sel={chosen === m.id}>
      <input type="radio" name="model" checked={chosen === m.id} onchange={() => (chosen = m.id)} />
      <span>
        <b>{m.label}</b> {m.stems.length}ステム{#if m.id === current}<span class="cur">今のモデル</span>{/if}
        {#if app.modelStatus[m.id] && !app.modelStatus[m.id].downloaded}
          <span class="dl" title="分離の前に自動でダウンロードする">未ダウンロード{m.size_mb ? `（約${m.size_mb}MB）` : ''}</span>
        {/if}<br />
        <small class="muted">{m.stems.map((s) => NAMES[s] ?? s).join(' / ')}{m.size_mb ? `・約${m.size_mb}MB` : ''}</small>
        {#if m.note}<br /><small class="faint">{m.note}</small>{/if}
      </span>
    </label>
  {:else}
    <p class="muted">モデルの一覧を読み込めませんでした。</p>
  {/each}
{/snippet}

{#if app.dialog === 'import' && app.pendingImport}
  <div class="scrim" role="presentation" onclick={(e) => { if (e.target === e.currentTarget) app.dialog = null }}>
    <div class="dlg" role="dialog" aria-modal="true" aria-labelledby="imp-title">
      <h2 id="imp-title">ステムに分離</h2>
      <p class="file mono">{app.pendingImport.name}</p>
      {@render modelList(undefined)}
      <div class="btns">
        <button onclick={() => (app.dialog = null)}>キャンセル</button>
        <button class="on" disabled={!chosen} onclick={() => chosen && startImport(chosen)}>分離を開始</button>
      </div>
    </div>
  </div>
{/if}

{#if app.dialog === 'reseparate' && app.project}
  <div class="scrim" role="presentation" onclick={(e) => { if (e.target === e.currentTarget) app.dialog = null }}>
    <div class="dlg" role="dialog" aria-modal="true" aria-labelledby="resep-title">
      <h2 id="resep-title">分離モデル・ステム数を変更</h2>
      <p class="file">{app.project.name}</p>
      {@render modelList(app.project.model)}
      <p class="faint note2">分け直している間も今のステムで再生できる。キー・テンポ・ループ・解析の補正はそのまま残り、同じ名前のステムの音量やミュートも引き継ぐ。終わったら解析をやり直す。</p>
      <div class="btns">
        <button onclick={() => (app.dialog = null)}>キャンセル</button>
        <button class="on" disabled={!chosen || chosen === app.project.model} onclick={() => chosen && reseparate(chosen)}>分け直す</button>
      </div>
    </div>
  </div>
{/if}

{#if app.dialog === 'settings'}<SettingsDialog />{/if}

{#if app.dialog === 'shortcuts'}
  <div class="scrim" role="presentation" onclick={() => (app.dialog = null)}>
    <div class="dlg" role="dialog" aria-modal="true">
      <h2>キーボードショートカット</h2>
      <table>
        <tbody>
          <tr><td>Space</td><td>再生 / 一時停止</td></tr>
          <tr><td>Home</td><td>先頭（ループ ON ならループ開始）へ</td></tr>
          <tr><td>L</td><td>ループ ON/OFF</td></tr>
          <tr><td>A / B</td><td>今の位置をループの開始 / 終了に</td></tr>
          <tr><td>↑ / ↓</td><td>キーを半音上げる / 下げる</td></tr>
          <tr><td>← / →</td><td>1拍戻る / 進む（Shift で1小節）</td></tr>
          <tr><td>{MOD}O</td><td>音声ファイルを開く</td></tr>
          <tr><td>{MOD}E</td><td>ミックスを書き出し</td></tr>
          <tr><td>{MOD},</td><td>設定</td></tr>
          <tr><td>{MOD}ホイール</td><td>タイムラインの拡大 / 縮小</td></tr>
          <tr><td>{ALT}クリック</td><td>スナップせずにシーク</td></tr>
          <tr><td>波形をドラッグ</td><td>ループ区間を指定</td></tr>
          <tr><td>キーレーンを右クリック</td><td>その区間の調を修正</td></tr>
        </tbody>
      </table>
      <div class="btns"><button onclick={() => (app.dialog = null)}>閉じる</button></div>
    </div>
  </div>
{/if}

{#if app.job}
  <div class="job">
    <span>{app.job.phase === 'download' ? 'モデルをダウンロード中…' : app.job.label}</span>
    <div class="bar"><div style:width="{Math.round(app.job.progress * 100)}%"></div></div>
    <span class="mono muted">{Math.round(app.job.progress * 100)}%</span>
    <button class="small" onclick={cancelJob}>キャンセル</button>
  </div>
{/if}

{#if app.error}
  <div class="err" role="alert">
    <span>{app.error}</span>
    <button class="ghost small" onclick={() => (app.error = null)} aria-label="閉じる"><Icon name="x" /></button>
  </div>
{/if}

{#if app.notice}
  <div class="err note" role="status">
    <span>{app.notice}</span>
    <button class="ghost small" onclick={() => (app.notice = null)} aria-label="閉じる"><Icon name="x" /></button>
  </div>
{/if}

{#if app.loading}
  <div class="loading">読み込み中…</div>
{/if}

<style>
  .scrim { position: fixed; inset: 0; z-index: 40; background: rgba(0, 0, 0, 0.5); display: grid; place-items: center; }
  .dlg { width: min(440px, calc(100vw - 24px)); padding: 18px 20px; background: var(--bg-3); border: 1px solid var(--line-2); border-radius: 10px; }
  h2 { margin: 0 0 8px; font-size: 15px; font-weight: 500; }
  .file { margin: 0 0 14px; color: var(--text-2); word-break: break-all; }
  .opt { display: flex; gap: 10px; align-items: flex-start; padding: 10px; margin-bottom: 8px; border: 1px solid var(--line-2); border-radius: 6px; cursor: pointer; line-height: 1.6; }
  .opt.sel { border-color: var(--accent); background: rgba(143, 135, 234, 0.08); }
  .opt input { margin-top: 4px; accent-color: var(--accent); }
  b { font-weight: 500; margin-right: 6px; }
  .cur { margin-left: 8px; padding: 1px 6px; font-size: 10px; border-radius: 4px; background: var(--accent-bg); color: #ecebff; }
  .dl { margin-left: 8px; padding: 1px 6px; font-size: 10px; border-radius: 4px; background: #4a3b12; color: #fbe3b0; }
  .note2 { font-size: 11px; line-height: 1.6; margin: 4px 0 0; }
  .btns { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }
  table { border-collapse: collapse; width: 100%; }
  td { padding: 4px 6px; border-bottom: 1px solid var(--line); }
  td:first-child { font-family: var(--mono); color: var(--text-2); white-space: nowrap; width: 40%; }
  .job {
    position: fixed; left: 50%; bottom: 16px; transform: translateX(-50%); z-index: 35;
    display: flex; align-items: center; gap: 10px; padding: 8px 12px;
    background: var(--bg-3); border: 1px solid var(--line-2); border-radius: 8px; box-shadow: 0 8px 24px rgba(0,0,0,.5);
  }
  .bar { width: 220px; height: 6px; background: var(--bg-0); border-radius: 3px; overflow: hidden; }
  .bar div { height: 100%; background: var(--accent); transition: width 0.2s; }
  .err {
    position: fixed; top: 70px; left: 50%; transform: translateX(-50%); z-index: 45; display: flex; align-items: center; gap: 8px;
    padding: 6px 6px 6px 12px; background: var(--mute-bg); border: 1px solid var(--danger); border-radius: 6px; color: #ffd9d9;
  }
  .note { background: #17352b; border-color: var(--ok); color: #d6f5e9; }
  .loading { position: fixed; inset: 0; z-index: 30; display: grid; place-items: center; background: rgba(0,0,0,.35); color: var(--text-2); }
</style>
