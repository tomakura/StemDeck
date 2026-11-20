# 音声エンジン スパイク結果（手順2）

計測日: 2026-11-20 / 環境: Windows 11, RTX 4070 Ti, Chrome 156（Browser pane。WebView2 も同じ Chromium 系）
再現手順: `npm --prefix frontend run dev` → `http://localhost:5173/spike/`、HQ チャンクは `uv run python scripts/spike_render.py [曲] --semis 3 --tempo 1.0` で作る。

## 結論（決定した方式）

| 項目 | 決定 | プランからの変更 |
|---|---|---|
| リアルタイム経路 | **Signalsmith Stretch**（`signalsmith-stretch` 1.3.2、MIT）を**ステムごとにバッファモードで1ノード** | `rubberband-web` とバス方式をやめた |
| テンポ | ノードの `rate` に任せる（遅延補正もノード側） | `playbackRate` の小細工は不要になった |
| 高音質レンダ | `pedalboard.time_stretch`、**R2 エンジン（`high_quality=False`）** | R3 は使わない |
| 一定オフセット | 設定ごとにクリック音で一度だけ測り、レンダ結果から取り除く（`render.measure_offset`） | 追加 |
| チャンク | 8 秒、余白 0.5 秒、重なり 30 ms（等パワーのフェードを焼き込み） | プランどおり |
| バス方式 | CPU が厳しいときの退避策として残すだけ | 既定ではなくなった |

## 1. rubberband-web は使えない
- `rubberband-web` 0.2.1（2022年から更新なし）は、Chrome 156 では OfflineAudioContext でも通常の AudioContext でも**無音しか出さない**。ログには `Rubberband engine version 0` と出るだけで、エラーは出ない。ノードの生成を遅らせても直らない。
- 代わりに使う Signalsmith Stretch は公式の WASM/AudioWorklet ビルドで、ライセンスは MIT（rubberband-web は GPL）。
  - 機能: バッファの再生位置、`rate`、`semitones`、ループ区間、予約変更（`schedule({output})`）、自分の遅延の補正。これが再生エンジンの要件とほぼそのまま一致する。

## 2. CPU 負荷（OfflineAudioContext で 20 秒ぶんを処理した時間）
+3 半音、rate 1.1、ステレオ。占有率 ≒ 処理時間 / 20 秒（オーディオスレッドに対する割合）。

| ステム数 | ステムごとのバッファモード | バス方式（ノード2本） |
|---|---|---|
| 1 | 3.3 % | — |
| 2 | 6.9 % | 4.7 % |
| 4 | 12.9 % | 4.9 % |
| 6 | 20.2 % | 5.0 % |

- `preset: "cheaper"` はほとんど効かなかった（6本で 3.4 秒 → 3.2 秒）。
- 6ステムでも占有率は約20%で、余裕がある。ステムごとにすると、
  - ノードの後ろにゲインを置けるので**フェーダーが即座に効く**（バス方式だと遅延ぶん遅れる）
  - シーク、ループ、テンポをノードがそのまま扱える
- だからステムごとの方式を採る。
- 注意: 計測は pane が隠れた状態で行ったので、数値はやや楽観的かもしれない。実際の曲で鳴らして音切れが出たら、バス方式に退避する。

## 3. 時刻の精度
- Signalsmith のバッファモードで、`output` に予約した時刻と実際に鳴った時刻のずれは **0.4〜1.5 ms**（±5 半音、rate 0.8〜1.25）。
- pedalboard の **R3（`high_quality=True`）はピッチを変えると時間がずれていく**。
  - クリック列で計測すると、+1 半音で 1 分あたり約 −70 ms、+3 半音/等速で約 +40 ms
  - 4分の曲だとボーカルとドラムが 0.1〜0.3 秒ずれる計算で、使えない。テンポだけ変える場合はずれない
  - `preserve_formants`、`use_long_fft_window` を変えても同じだった
- **R2（`high_quality=False`）はずれない**（30 秒で 10 サンプル以内）うえに 2〜3 倍速い（60 秒の素材を 0.7〜2.9 秒で処理）。
  - `tests/test_render.py::test_no_timing_drift` が R3 を検出できることも確認済み
- R2 は設定ごとに**一定の遅延**（−4〜+8 ms）を足す。例: +3 半音で −138 サンプル、−12 半音で +373 サンプル。
  - これをクリック音で一度だけ測って取り除く（`measure_offset`、結果は lru_cache）
  - 取り除いたあとのずれは ±1 ms 以内（`test_constant_offset_is_removed`）

## 4. チャンクのつなぎ目
- `tests/test_render.py` で、チャンクを重ねてつないだものと一括レンダを比べる（±5 半音、テンポ 0.8〜1.25）。
  - 長さが一致する
  - 200 ms ごとの RMS の差が 1.5 dB 未満
  - つなぎ目でのサンプル間の段差が、一括レンダ全体の最大値を超えない（クリックなし）
- キャンセルはチャンク1個ぶんで止まる。キャッシュはアトミックに書く。

## 5. リアルタイム → 高音質の切り替え
- 同じ区間をリアルタイム経路と高音質経路で別々にオフラインレンダし、包絡の相互相関で時間差を測った（`window.measureSwitchAlignment()`）。

| 設定 | 補正前（2/6/10/14 秒） | オフセット補正後 |
|---|---|---|
| +3 半音、等速 | 6.6 / 8.4 / 3.5 / 4.3 ms | 3.2 / 5.4 / −0.6 / −0.6 ms |
| −5 半音、1.25 倍 | −4.4 / −7.0 / −2.5 / −3.5 ms | 0.1 / −2.6 / 6.7 / 1.2 ms |

- 補正で系統的なずれは消えた（平均 1〜2 ms）。残っている ±5 ms 程度のばらつきは、アルゴリズムの違う2つの出力を包絡で比べていることによる測定のぶれとみている。
- 30 ms のクロスフェードなら目立たない見込みだが、**最終判断は実際の曲での試聴**（下記の未確認事項）。
  - エンジン側には、設定ごとの微調整用に遅延補正の値を持たせておく。

## 6. 実装上の注意
- `vite.config.ts` に `optimizeDeps.exclude: ['signalsmith-stretch']` と `es2022` ターゲットが必要。
  - このライブラリは processor クラスを `toString()` して Worklet に送るので、esbuild がクラスフィールドを書き換えると `__publicField is not defined` で落ちる
- Signalsmith の生成（`SignalsmithStretch(ctx)`）と `addBuffers` は Promise。OfflineAudioContext でも動く。
- ライセンス: Signalsmith は MIT、pedalboard と Rubber Band は GPLv3。配布する場合は pedalboard 側の条件を確認する。

## 未確認（ユーザーの試聴が必要）
1. 実際の曲でスパイクページ C を使い、「切り替えあり再生」で切り替えの瞬間にプチッという音や音色の跳びがないかを聴く（`spike_render.py <曲> --semis 3`）。
2. **Signalsmith のリアルタイム音質が R2 オフラインと同等なら、高音質への自動切り替え（手順6）自体を省く**という単純化ができる。ページ C の「リアルタイムのみ」と「一括レンダ」を聴き比べて判断する。
3. pywebview（WebView2）上で 6 ステムを鳴らしたときに音切れがないこと。
