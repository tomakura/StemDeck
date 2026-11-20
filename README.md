# StemDeck

曲をステム（ボーカル・ドラム・ベースなど）に自動で分解して、DAW 風のタイムラインでミックスし直せる Windows 用のデスクトップアプリです。ドラム以外のステムは、再生しながらキーとテンポを変えられます。

## できること

- ステム分離：BS-RoFormer（4 / 6ステム）または Demucs を選んで、GPU で分離します。分けたあとからモデルやステム数を変えて分け直すこともできます。
- ミキサー：ステムごとにソロ・ミュートと音量を設定できます。マスター音量とピークメーターも付いています。
- キーとテンポ：再生したまま半音単位でキーを、BPM でテンポを変えられます。ドラムなど、キーに追従させないステムも選べます。
- 高音質再生：キーやテンポを変えると、バックグラウンドで Rubber Band による高音質版を作ります。できた区間から自動で高音質版に切り替わり、波形が明るくなります。
- 解析：BPM・拍・小節の頭と調を自動で推定します。転調する曲は区間ごとに調を出します。推定結果は小節ルーラー、拍スナップ、A/B ループに使います。
- 書き出し：今のミックスを WAV（16 / 24bit）で書き出します。音割れしそうなときは自動で音量を抑えます。
- モデル管理：分離モデルの重みは設定画面から選んでダウンロード・削除します。

## 動作環境

- Windows 10（1809 以降）/ Windows 11、64 ビット
- NVIDIA の GPU（CUDA）を推奨します。GPU がなくても動きますが、分離はかなり遅くなります。
- 初回のセットアップには、ネット接続と 10 GB 程度の空き容量が必要です。

## インストール

[Releases](../../releases) から `StemDeck-<version>-Setup.exe` をダウンロードして実行します。管理者権限は要りません。インストール中に Python 3.12 と依存パッケージを準備するため、しばらく時間がかかります。モデルの重みはインストーラーに含まれていないので、設定画面から、または最初に分離するときにダウンロードします。

保存先やアンインストールの挙動については [docs/windows.md](docs/windows.md) を参照してください。

## 開発

必要なもの：[uv](https://docs.astral.sh/uv/)、Node.js / npm

```powershell
uv sync
npm --prefix frontend install
npm --prefix frontend run build
uv run python -m backend.app        # アプリのウィンドウで起動（run.bat でも同じ）
```

UI を開発するときは、Vite の dev サーバーとバックエンドを別々に起動します。

```powershell
npm --prefix frontend run dev
uv run python -m backend.app --dev
```

テストは `uv run pytest` で実行します（GPU で実際のモデルを動かすテストは `-m "not gpu"` で外せます）。インストーラーのビルド方法は [docs/windows.md](docs/windows.md) にあります。

### 構成

| 場所 | 中身 |
| --- | --- |
| `backend/` | Python（FastAPI）。分離、解析、高音質レンダ、書き出し、プロジェクトと設定の保存 |
| `frontend/` | Svelte 5 + TypeScript の UI。再生エンジン（Web Audio + Signalsmith Stretch）は `frontend/src/audio/engine.ts` |
| `launcher/` | インストール版のランチャー（Rust） |
| `installer/` | Inno Setup のインストーラー定義 |
| `docs/` | 設計の検証記録（[spike.md](docs/spike.md)、[models.md](docs/models.md)）と Windows 版の説明 |

## ライセンス

[GPL-3.0-or-later](LICENSE) です。

主な依存とそのライセンスは次のとおりです。

- [pedalboard](https://github.com/spotify/pedalboard)（Rubber Band を含む）：GPLv3
- [Signalsmith Stretch](https://signalsmith-audio.co.uk/code/stretch/)：MIT
- [Demucs](https://github.com/facebookresearch/demucs)：MIT
- [bs-roformer-infer](https://github.com/openmirlab/bs-roformer-infer)：MIT

分離モデルの重みはこのリポジトリに含まれていないので、それぞれの配布元からダウンロードします。重みのライセンスはモデルごとに異なります。特に BS-RoFormer SW の重みはライセンスがはっきりしないため、個人での利用にとどめてください。
