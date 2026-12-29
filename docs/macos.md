# macOS 版のビルドとインストール

`dist/StemDeck-<version>-macOS-arm64.dmg` を開き、`StemDeck.app` を「アプリケーション」フォルダーへドラッグする。
Python 3.12・音声処理ライブラリ・ffmpeg をアプリに同梱しているため、インストール時のダウンロードはない。
モデルの重みは同梱せず、設定画面または最初の分離時にダウンロードする。

Apple シリコン（M1 以降）の Mac、macOS 12.3 以降向け。分離は Apple GPU（MPS）で行う。
PyTorch 2.7 が Intel Mac 向けのビルドを配布していないため、Intel Mac には対応しない。

## 初回起動

Apple の公証（Developer ID 署名）を受けていないため、初回は Gatekeeper に止められる。

1. `StemDeck.app` を開くと「開けません」という警告が出るので、「完了」で閉じる。
2. システム設定 →「プライバシーとセキュリティ」の下にある「"StemDeck" は…」の「このまま開く」を押す。
3. もう一度開き、確認ダイアログで「開く」を押す。

ターミナルでは `xattr -dr com.apple.quarantine /Applications/StemDeck.app` で同じ状態にできる。

## 起動と保存先

`Contents/MacOS/StemDeck`（シェルスクリプト）が、同梱の Python を `exec` で起動する。
アプリ本体には書き込まないため、署名を保ったまま読み取り専用の場所（DMG 上など）からも起動できる。

| 内容 | 既定の保存先 |
| --- | --- |
| アプリ・Python・依存ライブラリ | `/Applications/StemDeck.app` |
| プロジェクト・設定・直接取得するモデル | `~/Library/Application Support/StemDeck/data` |
| Demucsモデル | `~/.cache/torch/hub/checkpoints` |
| BS-RoFormer SWモデル | `~/.cache/bs-roformer-infer` |
| librosa（numba）のコンパイルキャッシュ | `~/Library/Caches/StemDeck/numba` |
| 起動ログ | `~/Library/Logs/StemDeck/app.log` |

`STEMDECK_DATA_DIR` が設定されていれば、その場所を使う。モデルのキャッシュは開発版と共用する。
アンインストールは `StemDeck.app` をゴミ箱に入れる。プロジェクト・設定・モデル・ログは残るので、不要なら上の場所を削除する。
起動後にエラーで終了したときは、ダイアログにログの場所を表示する。

## ビルド

必要なもの: Apple シリコンの Mac、Xcode コマンドラインツール、uv、Node.js/npm。

```bash
./scripts/build-macos.sh
```

フロントエンドをビルドし、uv が管理する CPython 3.12（python-build-standalone、再配置可能）をアプリに複製する。
`uv export --frozen --no-dev` で書き出したロック済みの依存を、ハッシュを確認しながらその Python に直接インストールする。
macOS では PyTorch を PyPI の MPS 対応ビルドから、Windows / Linux では CUDA 12.8 ビルドから取得する（`pyproject.toml` の `tool.uv.sources`）。
アプリ全体をアドホック署名し、`codesign --verify --deep --strict` で確認してから DMG（APFS・LZFSE圧縮）を作る。
生成物と SHA256 ファイルは `dist/`、中間ファイルは `build/macos/` に出力する。
アイコンの `assets/stemdeck.icns` は `scripts/make-icns.sh`（`rsvg-convert` が必要）で `assets/stemdeck.svg` から再生成する。

## 検証（2026-12-15、M4 Pro・macOS 27.2.1）

- GPU マーク以外のテスト118件成功（MPS でのキャンセルのテストを含む）。`npm --prefix frontend run check` はエラー・警告とも0。
- GPU テスト4件（4モデルの実分離・ステム名と順序・進捗・残差）が MPS で成功。
- 10秒の音声で MPS と CPU を比較：htdemucs_6s は 0.6秒 / 3.1秒、bs_roformer_4s は 5.3秒 / 8.5秒。
- `open` で起動したアプリを、LaunchServices がバンドル ID `io.github.tomakura.stemdeck` の StemDeck として登録することを確認。
- マウントした DMG（読み取り専用）から起動し、同梱 ffmpeg での mp3 デコード、htdemucs_6s での分離、解析まで成功。
- 実アプリの WKWebView で、AudioWorklet・WebAssembly・ネイティブダイアログ用 API を確認。最近のプロジェクトを開き、Space キーで再生すると5秒で再生位置が5秒進むことを確認。
- 起動・分離・解析後もアプリの署名が有効なまま（バンドル内にファイルが増えない）であることを確認。

インターネットからダウンロードしたときの Gatekeeper の挙動と、スピーカーからの試聴は確認していない。
