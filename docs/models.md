# 分離モデルの検証

計測日: 2026-11-20 / 環境: Windows 11, RTX 4070 Ti 12GB, Python 3.12, torch 2.7.1+cu128
曲: 市販曲のブートレグ（WAV）（5分30秒、44.1kHz/24bit ステレオ）
再現手順: `uv run python scripts/model_bench.py "<曲>"` → `npm --prefix frontend run dev` → `/spike/models.html`

## 計測結果（実曲 5分30秒）

| モデル | ステム | 分離時間 | 実時間比 | VRAM ピーク | 重み | 長さ一致 | 残差（mix − Σステム） |
|---|---|---|---|---|---|---|---|
| Demucs htdemucs_ft | 4 | 22.7 s | ×14.5 | 0.54 GiB | 320 MB | OK | −19.9 dB |
| Demucs htdemucs_6s | 6 | 5.0 s | ×65.9 | 0.61 GiB | 55 MB | OK | −21.2 dB |
| **BS-RoFormer SW** | 6 | 28.1 s | ×11.7 | 3.51 GiB | 667 MB | OK | **−31.3 dB** |
| BS-RoFormer MUSDB18HQ (ZFTurbo) | 4 | 24.5 s | ×13.4 | 3.01 GiB | 503 MB | OK | −27.6 dB |
| **Stem Fission Small**（2026-12-29 計測） | 4 | 29.1 s | ×11.3 | 2.91 GiB | 1692 MB | OK | −27.3 dB |

- 分離時間はモデルを読み込んだあとの値。初回のロードは1〜2秒（重みのダウンロードは別）。
- 残差は「各ステムを足すと原曲にどれだけ戻るか」を表すだけで、分離の質そのものではない。それでも RoFormer の2つは 8〜11 dB 原曲に近い。
- VRAM は RoFormer でも 3.5GiB 以下なので、12GB のカードなら余裕がある。

## 動作確認と導入方法
- **BS-RoFormer は `bs-roformer-infer` 0.1.5（PyPI、MIT）を固定して入れた。** 依存は torch 以外ほぼ純 Python（ml-collections、rotary-embedding-torch、beartype、absl-py）。demucs と torch 2.7.1 とは衝突しない。
  - git の最新版は、外部の git から直接入れることになるので許可されず、入れなかった。0.1.5 で SW は動く。
- **python-audio-separator は入れなかった。**
  - `onnx-weekly`（開発版）、`samplerate==0.1.0` 固定、torchvision などを持ち込むうえ、目当ての SW と ZFTurbo の4ステム版はどちらもそのモデル一覧に見当たらなかった。
- 推論は `backend/separation.py` が自前の重ね合わせループで行う。bs_roformer の `demix_track`（MIT）と同じ方式で、チャンクの合間に進捗とキャンセルを入れられるようにした。
- ZFTurbo の4ステム版の設定にある `mlp_expansion_factor: 2` を、bs_roformer のモデルクラスは受け取らない（4 固定）。そのままだと重みの形が合わずに読み込めないので、構築時に注入している（`_build_roformer`）。

## 候補ごとのメモ
- **BS-RoFormer SW**（jarredou 作、`enerjazzer/BS-ROFO-SW-Fixed` に再ホスト）
  - 6ステム（vocals/drums/bass/guitar/piano/other）
  - ダウンロードは sha256 で検証される。保存先は `~/.cache/bs-roformer-infer/`
  - **重みのライセンスは不明**（元の配布アカウントは削除済み）。個人で使う分には問題になりにくいが、アプリを配布するなら同梱はできない。
- **BS-RoFormer MUSDB18HQ（ZFTurbo v1.0.12）**
  - 4ステム。公表 SDR は MUSDB test の平均 9.65、Multisong の平均 9.38（other は 5.96）
  - 学習データは MUSDB18HQ の100曲だけ。保存先は `data/models/bs_roformer_4s/`
  - sha256 は計測時の値 `3e9daecd…68fb` を控えた。公式には検証値の公表がない。
- **Stem Fission**（Meta、2026-12 公開。[論文](https://arxiv.org/abs/2612.27694)）
  - 4ステム。コードも重みも MIT。論文の平均 cSDR は 14.97 dB だが、Small の精度は公表されていない。
  - 公式パッケージは torch 2.11 以上が必要で、2.7.1 に固定している Demucs と両立しない。Small に要る部分だけを `backend/stem_fission.py` に取り込んだ。出力は公式の実装と一致する（差は −158 dB）。
  - 品質は公式の `medium`（重なり2）に固定した。`highest`（重なり4）は時間が2倍かかり、Large との近さは変わらなかった。
  - **Large は入れなかった。** RTX 4070 Ti では一番軽い設定でも5分30秒の曲に324秒かかり、試聴でも差が分かりにくかった。
  - 保存先は `data/models/stem_fission_small/`。sha256 で検証する。
- **Mel-RoFormer**: 公開されている複数ステム（4/6ステム）の重みは見つからなかった。
  - ZFTurbo の Mel-RoFormer は実験的な学習の一覧があるだけで、ステム構成がはっきりしない。bs-roformer-infer にもアーキテクチャが入っていない。今回は対象外にした。
- 参考: Demucs htdemucs_6s は速い（×66）が、ピアノの精度が低いと公式に書かれている。

## API への反映
- 選べるモデルは `separation.MODELS` に定義する。
- `GET /api/separation/models` は `{モデルID: {label, stems, size_mb, note}}` を返す。
- 取り込み時は `model` にモデル ID を渡す。
  - 従来の `stems: 4|6` も使える。その場合は `DEFAULT_FOR_COUNT` で決まるモデルになる。
- モデルごとのステム名と並び順の違いは `canonicalize()` で吸収する。返すステムは常に vocals → drums → bass → guitar → piano → other の順。

## 既定のモデル
`/spike/models.html` での聴き比べをもとに決めた。Demucs と BS-RoFormer では、4ステムも6ステムも BS-RoFormer のほうがきれいだった（2026-11-20）。
- 6ステムの既定: `bs_roformer_sw`（`DEFAULT_FOR_COUNT[6]`）
- 4ステムの既定: `stem_fission_small`（`DEFAULT_FOR_COUNT[4]`、2026-12-29 に `bs_roformer_4s` から変更）
  - 1:00〜1:40 では違いが分かりにくかったが、`bs_roformer_4s` は 0:40 と 2:40 からの各5秒で vocals に約 −25 dBFS の音を出し、Stem Fission と SW はほぼ無音だった。速さと VRAM は同程度。
- `MODELS` の並び: bs_roformer_sw → stem_fission_small → bs_roformer_4s → htdemucs_ft → htdemucs_6s
  - 設定の `default_model` が null のときは先頭のモデルを使うので、SW になる
- Demucs の2つは選択肢として残す（速い、VRAM が少ない、重みのライセンスがはっきりしている）