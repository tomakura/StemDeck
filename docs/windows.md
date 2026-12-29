# Windows 版のビルドとインストール

`dist/StemDeck-<version>-Setup.exe` を実行する。ユーザー専用インストールで、管理者権限は不要。
初回はネット接続と10 GB程度の空き容量が必要。Python 3.12・音声処理ライブラリをインストール中に準備する。
モデルの重みは同梱せず、設定画面または最初の分離時にダウンロードする。

Windows 10 1809以降 / Windows 11 のx64環境向け。WebView2がなければ、同梱したMicrosoft公式ブートストラッパーで準備する。
このPCで動作を確認したが、別のクリーンなWindows環境での検証は未実施。

## 起動と保存先

スタートメニューの **StemDeck** から起動する。インストール時にデスクトップショートカットも選べる。
Rust製の `StemDeck.exe` が、専用Pythonをコンソールなしで起動する。起動ごとのパッケージ同期やネット接続は不要。

| 内容 | 既定の保存先 |
| --- | --- |
| アプリ・専用Python・仮想環境 | `%LOCALAPPDATA%\Programs\StemDeck` |
| プロジェクト・設定・直接取得するモデル | `%LOCALAPPDATA%\StemDeck\data` |
| Demucsモデル | `%USERPROFILE%\.cache\torch\hub\checkpoints` |
| BS-RoFormer SWモデル | `%USERPROFILE%\.cache\bs-roformer-infer` |
| 起動ログ / 環境準備ログ | `%LOCALAPPDATA%\StemDeck\logs\app.log` / `install.log` |

`STEMDECK_DATA_DIR` が設定されていれば、その場所を使う。ライブラリのキャッシュ環境変数も従来どおり有効。
開発版の `data` は自動では移動しない。標準の共有モデルキャッシュは開発版・インストール版で共用する。

アンインストールではアプリ・専用Python・仮想環境を削除し、**プロジェクト・設定・モデル・ログは残す**。
起動中の更新・削除はランチャーのmutexで止めるため、アプリを終了してから行う。
環境準備が失敗した場合は、ログを確認して同じインストーラーを再実行する。

## ビルド

必要なもの: Node.js/npm、uv、Windows向けRust MSVCツールチェーン、Windows SDK (`rc.exe`)、Inno Setup 6.7以降。

```powershell
./scripts/build-installer.ps1
# Inno Setup / Windows SDK が別の場所にあるとき:
./scripts/build-installer.ps1 -Iscc 'C:\path\ISCC.exe' -Rc 'C:\path\rc.exe'
```

フロントエンドをビルドし、Rustランチャー・アプリ一式・ロックファイル・ビルドPCの `uv.exe` を同梱する。
ランチャーはCランタイムを静的リンクし、起動前のVisual C++ランタイム導入を不要にする。
Python環境は `uv sync --frozen --no-dev --managed-python --python 3.12` で作成する。
WebView2ブートストラッパーは公式URLから取得し、MicrosoftのAuthenticode署名を検証する。
生成物とSHA256ファイルは `dist/`、中間ファイルは `build/` に出力する。
アイコンの原図は `assets/stemdeck.svg`、ICOの再生成は `scripts/make-icon.ps1`。

## 検証（2026-11-20）

- GUIサブシステムのRust EXEと、16〜256pxの7サイズ入りICOを確認。
- ランチャーのDLLインポートを解析し、Visual C++ランタイムDLLへの依存がないことを確認。最終版への更新インストールと通常起動も成功。
- CPUテスト118件成功（GPUテスト4件は除外）。`npm --prefix frontend run check` はエラー・警告とも0。
- 標準フォルダーに実インストールし、専用Python 3.12とCUDA対応torchから起動。
- 実アプリのWebView2にPlaywrightで接続。設定画面の4モデルと取得状態を表示し、スクリーンショットを確認。
- 合成音声8秒をDemucs htdemucs_6sで実分離し、再生位置が進むことを確認。WAV出力は44.1 kHz / ステレオ / PCM 24bit / 352800フレーム。
- アンインストールで専用ランタイムを削除。プロジェクト・設定のSHA256が一致し、共有モデル3ファイルも保持。
- 隔離した導入先でPythonのダウンロードを禁止すると、ログに理由を記録して終了コード1を返す。
- 再導入後もプロジェクト・設定のハッシュが一致し、実画面から同じプロジェクトを開けることを確認。検証後は生成したテストプロジェクトだけを削除。
- 開発ツールと外部ffmpegがないPATHでも、導入先のPythonと同梱ffmpegで実音声をデコード。

画面・WAV・検証ログは `build/installed-settings.png`、`installed-smoke.png`、`install-smoke-export.wav`、`setup.log`、`uninstall.log`、`failure-setup.log`。
再生位置の進行は確認したが、この検証ではスピーカーからの試聴は行っていない。
