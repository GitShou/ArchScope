# Windows オフライン配布と更新

[第15優先の配布計画](03-plan.md#distribution)で追加したユーザー単位のインストール方法。対象は Windows x64。ソース版の [Setup.bat](../README.md#windows-start) と別に導入する。

## 利用者向け

### 初回の導入

1. 配布担当者から同じ版の `ArchScopeSetup.exe` と `payload.zip` を受け取り、同じフォルダーに置く。ZIP は展開しない。
2. 配布担当者が信頼できる経路で知らせた SHA-256 と次の出力を照合する。配布物に付属の `SHA256SUMS.txt` は転送ミスの検出に使える。同じ場所に置いたチェックサムだけでは配布元を認証できない。
3. 2ファイルが一致したら PowerShell でインストーラーを実行する。初回導入にネットワーク、管理者権限、利用者側での Python・Node.js のセットアップは不要。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\ArchScopeSetup.exe, .\payload.zip
.\ArchScopeSetup.exe
```

既定の導入先は `%LOCALAPPDATA%\Programs\ArchScope`。別の場所へ入れるときは空のユーザー専用フォルダーを `--destination` で指定する。導入後は次のコマンドで整合性を確認してから起動する。

```powershell
$folder = Join-Path $env:LOCALAPPDATA "Programs\ArchScope"
& "$folder\ArchScope.exe" --verify
& "$folder\ArchScope.exe" --check-runtime
& "$folder\ArchScope.exe"
```

- 引数なしで起動するとブラウザーが開く。既定ポートは 8765。変更する例は `& "$folder\ArchScope.exe" --port 8766 --open-browser`。終了時は起動元で Ctrl+C を押す。
- オフラインのままローカルのファイルを解析できる。リモート Git、AWS、外部 AI 等を使うには別途その接続先の登録、認証や必要な外部ツールが要る。
- CLI は `& "$folder\ArchScope.exe" --cli generate --repo C:\work\example --output C:\work\results`。`generate` のオプションはソース版と共通。Graphviz 指定時は別途実行ファイルを用意する。単体 HTML の生成には Web 画面を使う。GitLab CI 向けの非対話コマンド `archscope html` は Linux の CI 環境で使う。
- プロジェクトを登録する起点は版によらず同じ導入先。履歴 DB の既定値は `%LOCALAPPDATA%\ArchScope\history.sqlite` で、インストーラーは開いたり移行したりしない。プロジェクト一覧はワークスペースごとに分かれるため、起点の違うソース版の登録がそのまま見えるとは限らない。

### 操作ガイドを開く

0.1.1 以降では画面上部の「操作ガイド」から別タブで手順書を開ける。最初のプロジェクトを登録する前にも使える。19枚の画面と練習用 ZIP は同梱しており、ガイドのダウンロードやネット接続は不要。ガイドに掲載した画面の基準版は 0.1.0。

0.1.0 の利用者は以下の更新手順で新しい版を導入する。更新後にボタンが見えない場合は、旧版のサーバーを終了して新しい本体を起動し、ブラウザーを再読み込みする。

### 任意の MCP 導入

既定では手動操作のみの構成で導入する。MCP を使う場合、インストール時または追加時に `.\ArchScopeSetup.exe --with-mcp` を実行する。プロジェクトでの [共有設定と一時キー](05-detail.md#diagram-mcp-tools) は別途必要。外部クライアントには実行ファイル `%LOCALAPPDATA%\Programs\ArchScope\ArchScope-MCP.exe` と引数 `--port 8765` を設定する。接続時だけ `ARCHSCOPE_MCP_TOKEN` を渡し、ログ、履歴、設定ファイルには残さない。

共有を使わない構成へ戻すときは同じ版の `ArchScopeSetup.exe --without-mcp` を実行する。旧版を残すため、以前のランチャーが見えていても現行の選択が無効なら接続できない。クライアントの導入有無は権限管理の代わりにはならない。

### 更新と復旧

1. 処理を中断または終了して、MCP クライアントと本体を閉じる。DB 形式が変わる更新の前には履歴 DB、関連する WAL・SHM と必要な取得済みファイルをバックアップする。
2. 新しい配布物を初回と同じ方法で検証する。同じ導入先へ `ArchScopeSetup.exe` を実行する。オプションを省略すると MCP の選択を維持する。
3. `ArchScope.exe --verify` と `ArchScope.exe --check-runtime` を確認する。問題があれば `ArchScopeSetup.exe --rollback` で直前の構成に戻す。導入先を指定した場合は更新と復旧でも同じ `--destination` を使う。

インストーラーは自身に記録された ZIP のハッシュと展開後の各ファイルを検査する。版ごとに別ディレクトリへ置き、検査後に `archscope-install.json` を一括で切り替える。展開中や切替前に止まった場合は、直前の選択を使って作業を継続できる。同じセットアップを再実行して更新をやり直す。処理中に中断した一時ファイルや以前の版は自動削除しない。

ロールバックで切り替わるのはアプリ本体と MCP の選択。履歴データの変更や DB の移行は巻き戻らない。導入先を他人が書き換えられる状態では整合性の保証はできない。

## 開発者向け

Windows で Python 3.12 と uv を用意し、[フロントエンドのビルド](07-development.md#checks)を済ませてから専用仮想環境で実行する。依存取得には別途ネットワークまたは準備済みのキャッシュが必要になる。

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path (Get-Location) "dist\venv"
uv sync --frozen --no-dev --group distribution --python 3.12
$package = .\dist\venv\Scripts\python.exe -B tools/build_windows.py --version 0.1.1 | Select-Object -Last 1
```

[ビルド](../tools/build_windows.py)の最終行から生成先を取得する。中間ファイルは Windows の一時領域、生成先は `dist` 配下。版番号はリリースに合わせる。新しいディレクトリを毎回作るため旧成果物は上書きしない。ビルド時には PyInstaller と導入済み依存からランタイムとサーバーを収録し、フロントエンドからは構築済み JS・CSS を収録する。[操作ガイド](ArchScope-Guide.html)も収録し、正本とのバイト一致を確認する。配布前に署名、依存ライブラリ、解析器、アイコン、フォント等の再配布条件を確認する。[既存資産の留意点](01-reuse.md)を参照。

```powershell
.\dist\venv\Scripts\python.exe -B tools/verify_windows.py $package
# 旧版を保存している場合はそのフォルダー名に変更
$previous = "C:\releases\ArchScope-0.1.0"
.\dist\venv\Scripts\python.exe -B tools/verify_windows.py $package --previous $previous
```

[配布試験](../tools/verify_windows.py)は新規導入時と更新後に操作ガイドを取得し、ビルド元のファイルと照合する。検証には一時ユーザー領域を使い、子プロセスの PATH を System32 に限定する。MCP 未導入でのローカル解析・閲覧・注釈の保存・設計書の出力と、更新後の MCP 初期化、直前の構成への復旧、破損した更新の拒否を確認する。旧版を省略した場合は同一版で手動構成と MCP 併用構成を切り替える。[単体試験](../tests/test_offline_install.py)では更新中の中断、展開先制限、版の破損、MCP の選択保持を検査する。実際のクリーン OS、実 AWS、外部 AI との接続検証は別途必要。

## 0.1.1 の検証記録

2026年12月29日、Windows 11 の一時ユーザー領域で新規導入と 0.1.0 からの更新を検証した。どちらも導入後に操作ガイドを取得し、正本との一致を確認した。Edge での検索や画像拡大などの[操作結果](10-benchmarks.md#checks-guide)も記録した。

ローカル解析、注釈の保存、設計書出力、MCP の追加、直前の構成への復元、破損した更新の拒否を確認した。配布用にコピーした後、インストーラーと ZIP の SHA-256、ZIP 内の全2,906ファイルを再照合した。

署名なしのローカル検証版。配布試験の PATH は System32 に限定した。開発ツールを導入したことのない別端末での試験は未実施。

## 0.1.0 の検証記録

2026年12月24日に Windows 11 の一時ユーザー領域で配布物を検査した。セットアップとペイロードを組み合わせて試し、内包する2,905ファイルを照合した。新規導入と RC1 からの更新で、手動利用、Web 操作、Excel・PowerPoint・Word・PDF の出力、MCP の追加、旧構成への復元、破損した更新の拒否を確認した。配布用にコピーした後にも SHA-256 が一致した。

今回は署名なしのローカル検証版。PATH を System32 に限定したが、開発ツールを入れたことがない別端末での試験は未実施。チェックサムはファイルの一致を確認するためのもので、発行元の身元は保証しない。
