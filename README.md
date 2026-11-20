# StemDeck

曲をステム（ボーカル・ドラム・ベースなど）に自動で分解して、DAW 風のタイムラインでミックスし直せる Windows 用デスクトップアプリ。ドラム以外のキーとテンポを、再生しながら変えられる。

## できること

- **ステム分離**：BS-RoFormer（4 / 6ステム）または Demucs を選んで、GPU で分離する。分けたあとからモデルやステム数を変えて分け直すこともできる
- **ミキサー**：ステムごとにソロ・ミュート・音量。マスター音量とピークメーター付き
- **キーとテンポ**：再生したまま半音単位でキーを、BPM でテンポを変えられる。ドラムなど、キーに追従させないステムも選べる
- **高音質再生**：キーやテンポを変えると、裏で Rubber Band による高音質版を作る。できた区間から自動で切り替わり、波形が明るくなる
- **解析**：BPM・拍・小節の頭と調を自動で推定する。転調する曲は区間ごとに調を出す。小節ルーラー、拍スナップ、A/B ループに使う
- **書き出し**：今のミックスを WAV（16 / 24bit）で書き出す。音割れしそうなときは自動で音量を抑える
- **モデル管理**：分離モデルの重みは、設定画面から選んでダウンロード・削除する

## 動作環境

- Windows 10（1809 以降）/ Windows 11、64 ビット
- NVIDIA の GPU（CUDA）を推奨。GPU がなくても動くが、分離はかなり遅い
- 初回のセットアップに、ネット接続と 10 GB 程度の空き容量

## インストール

[Releases](../../releases) から `StemDeck-<version>-Setup.exe` を取ってきて実行する。管理者権限は要らない。インストール中に Python 3.12 と依存パッケージを準備するから、しばらく時間がかかる。モデルの重みは含まれていないので、設定画面か、最初に分離するときにダウンロードする。

保存先やアンインストールの挙動は [docs/windows.md](docs/windows.md) を見てくれ。

## 開発

必要なもの：[uv](https://docs.astral.sh/uv/)、Node.js / npm

```powershell
uv sync
npm --prefix frontend install
npm --prefix frontend run build
uv run python -m backend.app        # アプリのウィンドウで起動（run.bat でも同じ）
```

UI を開発するときは、Vite の dev サーバーとバックエンドを別々に立てる。

```powershell
npm --prefix frontend run dev
uv run python -m backend.app --dev
```

テストは `uv run pytest`（GPU で実際のモデルを動かすテストは `-m "not gpu"` で外せる）。インストーラーのビルド方法は [docs/windows.md](docs/windows.md) にある。

### 構成

| 場所 | 中身 |
| --- | --- |
| `backend/` | Python（FastAPI）。分離、解析、高音質レンダ、書き出し、プロジェクトと設定の保存 |
| `frontend/` | Svelte 5 + TypeScript の UI。再生エンジン（Web Audio + Signalsmith Stretch）は `frontend/src/audio/engine.ts` |
| `launcher/` | インストール版のランチャー（Rust） |
| `installer/` | Inno Setup のインストーラー定義 |
| `docs/` | 設計の検証記録（[spike.md](docs/spike.md)、[models.md](docs/models.md)）と Windows 版の説明 |

## ライセンス

[GPL-3.0-or-later](LICENSE)。

主な依存とそのライセンス：

- [pedalboard](https://github.com/spotify/pedalboard)（Rubber Band を含む）：GPLv3
- [Signalsmith Stretch](https://signalsmith-audio.co.uk/code/stretch/)：MIT
- [Demucs](https://github.com/facebookresearch/demucs)：MIT
- [bs-roformer-infer](https://github.com/openmirlab/bs-roformer-infer)：MIT

分離モデルの重みはこのリポジトリに含まれず、それぞれの配布元からダウンロードする。重みのライセンスはモデルごとに違う。特に BS-RoFormer SW の重みはライセンスがはっきりしないので、個人での利用にとどめてほしい。
