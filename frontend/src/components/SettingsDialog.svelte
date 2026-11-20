<script lang="ts">
  import { onMount } from 'svelte'
  import {
    app, cancelDownload, defaultModelId, deleteModel, downloadModel, reanalyze, refreshModelStatus, setSetting,
  } from '../lib/store.svelte'

  onMount(() => { refreshModelStatus() })

  const s = $derived(app.settings)
  let sensitivityChanged = $state(false)
</script>

{#if s}
  <div class="scrim" role="presentation" onclick={(e) => { if (e.target === e.currentTarget) app.dialog = null }}>
    <div class="dlg" role="dialog" aria-modal="true" aria-labelledby="set-title">
      <h2 id="set-title">設定</h2>

      <section>
        <h3>分離</h3>
        <label class="row">
          <span>既定のモデル</span>
          <select value={defaultModelId() ?? ''} onchange={(e) => setSetting('default_model', (e.currentTarget as HTMLSelectElement).value)}>
            {#each app.models as m (m.id)}
              <option value={m.id}>{m.label}（{m.stems.length}ステム）</option>
            {/each}
          </select>
        </label>
        <p class="hint">取り込みのときに最初から選ばれているモデル。取り込みのたびに変えることもできる。</p>
      </section>

      <section>
        <h3>モデル</h3>
        {#each app.models as m (m.id)}
          {@const st = app.modelStatus[m.id]}
          {@const dl = app.downloads[m.id]}
          <div class="model">
            <div class="mname">
              <span>{m.label}</span>
              <small class="faint">{m.stems.length}ステム{m.size_mb ? `・約${m.size_mb}MB` : ''}</small>
            </div>
            {#if dl}
              <div class="bar"><div style:width="{Math.round(dl.progress * 100)}%"></div></div>
              <span class="mono pct">{Math.round(dl.progress * 100)}%</span>
              <button class="small" onclick={() => cancelDownload(m.id)}>中止</button>
            {:else if st?.downloaded}
              <span class="ok">ダウンロード済み</span>
              <button class="small" onclick={() => { if (confirm(`${m.label} を削除する？（約${Math.round(st.bytes / 2 ** 20)}MB）\n次に使うときにまたダウンロードされる。`)) deleteModel(m.id) }}>削除</button>
            {:else}
              <span class="faint">未ダウンロード</span>
              <button class="small" onclick={() => downloadModel(m.id)}>ダウンロード</button>
            {/if}
          </div>
        {/each}
        <p class="hint">まだ落としていないモデルで分離すると、最初に自動でダウンロードする。</p>
      </section>

      <section>
        <h3>解析</h3>
        <div class="row">
          <span>転調の検出</span>
          <div class="seg">
            {#each [['off', 'オフ'], ['low', '控えめ'], ['normal', '標準']] as [v, label]}
              <button class:on={s.key_sensitivity === v}
                onclick={() => { setSetting('key_sensitivity', v as 'off' | 'low' | 'normal'); sensitivityChanged = true }}>{label}</button>
            {/each}
          </div>
        </div>
        <p class="hint">オフ：曲全体で1つの調。控えめ：16小節以上続いたときだけ転調とみなす。標準：8小節以上。平行調（例：B と G#m）の行き来は転調として扱わない。</p>
        {#if sensitivityChanged && app.project}
          <button class="small" onclick={() => { reanalyze(); sensitivityChanged = false }}>開いている曲を再解析して反映</button>
        {/if}
      </section>

      <section>
        <h3>再生</h3>
        <label class="row check">
          <input type="checkbox" checked={s.hq_playback} onchange={(e) => setSetting('hq_playback', (e.currentTarget as HTMLInputElement).checked)} />
          <span>高音質再生</span>
        </label>
        <p class="hint">キーやテンポを変えたら、裏で書き出しと同じ高音質版を作る。できた区間から自動で切り替わり、その区間の波形が明るくなる。</p>
        <div class="row">
          <span>リアルタイム処理の音質</span>
          <div class="seg">
            <button class:on={s.realtime_quality === 'standard'} onclick={() => setSetting('realtime_quality', 'standard')}>標準</button>
            <button class:on={s.realtime_quality === 'high'} onclick={() => setSetting('realtime_quality', 'high')}>高品質</button>
          </div>
        </div>
        <p class="hint">高品質は解析を2倍細かくする（CPU も約2倍）。再生中に切り替えると一瞬途切れることがある。</p>
      </section>

      <section>
        <h3>書き出し</h3>
        <div class="row">
          <span>WAV のビット深度</span>
          <div class="seg">
            <button class:on={s.export_bit_depth === 16} onclick={() => setSetting('export_bit_depth', 16)}>16bit</button>
            <button class:on={s.export_bit_depth === 24} onclick={() => setSetting('export_bit_depth', 24)}>24bit</button>
          </div>
        </div>
        <label class="row check">
          <input type="checkbox" checked={s.export_normalize} onchange={(e) => setSetting('export_normalize', (e.currentTarget as HTMLInputElement).checked)} />
          <span>音割れを防ぐ</span>
        </label>
        <p class="hint">ミックスのピークが -1 dBFS を超えるときだけ、全体の音量を下げて収める。小さいミックスはそのまま。</p>
      </section>

      <div class="btns"><button onclick={() => (app.dialog = null)}>閉じる</button></div>
    </div>
  </div>
{/if}

<style>
  .scrim { position: fixed; inset: 0; z-index: 40; background: rgba(0, 0, 0, 0.5); display: grid; place-items: center; }
  .dlg { width: min(520px, calc(100vw - 24px)); max-height: 90vh; overflow: auto; padding: 18px 20px; background: var(--bg-3); border: 1px solid var(--line-2); border-radius: 10px; }
  h2 { margin: 0 0 4px; font-size: 15px; font-weight: 500; }
  h3 { margin: 0 0 8px; font-size: 12px; font-weight: 500; color: var(--text-2); }
  section { padding: 12px 0; border-bottom: 1px solid var(--line); }
  .row { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 28px; }
  .row.check { justify-content: flex-start; gap: 8px; cursor: pointer; }
  .row input[type='checkbox'] { accent-color: var(--accent); width: 15px; height: 15px; }
  select { font: inherit; color: var(--text); background: var(--bg-4); border: 1px solid var(--line-2); border-radius: var(--radius); height: 26px; padding: 0 6px; max-width: 300px; }
  .seg { display: flex; gap: 2px; }
  .seg button { min-width: 64px; }
  .hint { margin: 4px 0 6px; font-size: 11px; color: var(--text-3); line-height: 1.6; }
  .btns { display: flex; justify-content: flex-end; margin-top: 14px; }
  .model { display: flex; align-items: center; gap: 8px; min-height: 32px; border-bottom: 1px solid var(--line); }
  .model:last-of-type { border-bottom: none; }
  .mname { flex: 1; min-width: 0; display: flex; flex-direction: column; line-height: 1.3; }
  .mname span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .ok { color: var(--ok); font-size: 11px; }
  .bar { width: 110px; height: 6px; background: var(--bg-0); border-radius: 3px; overflow: hidden; }
  .bar div { height: 100%; background: var(--accent); transition: width 0.2s; }
  .pct { width: 34px; text-align: right; font-size: 11px; color: var(--text-2); }
</style>
