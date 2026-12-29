# ArchScope 開発規約 v0.4

[AGENTS.md](../AGENTS.md) と本規約に従う。仕様を変更するときは、同じ変更単位で[仕様書](02-spec.md)、[画面設計](04-screen-design.md)、[対応台帳](08-priority-s.md)、正解データと試験を更新する。[実装状況](11-status.md)の基準コミットと対象範囲、[検証記録](10-benchmarks.md)の試験条件、[開発計画](03-plan.md#improvements)の残作業も照合する。

## 変更先を探す

| 対象 | 主な実装 |
|---|---|
| CLI・Web の入口 | [cli.py](../src/archscope/cli.py)、[web.py](../src/archscope/web.py)。共通の解析処理は [analysis.py](../src/archscope/analysis.py) に置く |
| 対象の探索・静的解析 | [workspace.py](../src/archscope/workspace.py)、[discover.py](../src/archscope/discover.py)、[adapters.py](../src/archscope/adapters.py) と言語別の解析処理 |
| AWS 照合・AI 調査 | [reconciliation.py](../src/archscope/reconciliation.py)、[assist.py](../src/archscope/assist.py)、[investigate.py](../src/archscope/investigate.py) |
| 起動環境・接続設定・費用 | [connections.py](../src/archscope/connections.py) で Web・CLI 共通の接続条件と既定値を扱う。[limits.py](../src/archscope/limits.py) で料金計算と上限の判定を行う |
| 保存先の識別 | [project_scope.py](../src/archscope/project_scope.py) と[既存データの対応表](05-detail.md#storage-identity)。登録世代による履歴の分離と月額台帳の継続を別々に試験する |
| プロジェクト・Git・図の保存 | [projects.py](../src/archscope/projects.py)、[git_source.py](../src/archscope/git_source.py)、[layout_store.py](../src/archscope/layout_store.py)、[projects.tsx](../frontend/src/projects.tsx)、[editSession.ts](../frontend/src/editSession.ts) |
| ジョブ・解析履歴 | [jobs.py](../src/archscope/jobs.py)、[run_lifecycle.py](../src/archscope/run_lifecycle.py)、[history.py](../src/archscope/history.py) |
| 入力の検出と再利用 | [input_files.py](../src/archscope/input_files.py)、[analysis_cache.py](../src/archscope/analysis_cache.py)、[iac_cache.py](../src/archscope/iac_cache.py)、[iac_resolvers.py](../src/archscope/iac_resolvers.py) |
| 選択・非表示・出力順 | [workspaceNavigation.ts](../frontend/src/workspaceNavigation.ts)、[resourceRows.ts](../frontend/src/resourceRows.ts)、[awsComparison.ts](../frontend/src/awsComparison.ts) |
| 物理図の配置と中継 | [networkPlacement.ts](../frontend/src/networkPlacement.ts)、[physical_relays.json](../src/archscope/physical_relays.json)、[diagram_transfer.py](../src/archscope/diagram_transfer.py) |
| 画面・図の生成と編集 | [main.tsx](../frontend/src/main.tsx)、[viewModel.ts](../frontend/src/viewModel.ts)、[editModel.ts](../frontend/src/editModel.ts)、[position.ts](../frontend/src/position.ts) |
| 共有範囲・単一 HTML | [share.ts](../frontend/src/share.ts)、[standalone.ts](../frontend/src/standalone.ts) |
| 履歴と CI の比較 | [graph_facts.py](../src/archscope/graph_facts.py)、[ci_review.py](../src/archscope/ci_review.py)、[ci_checkout.py](../src/archscope/ci_checkout.py) |
| 設計資料・共有制限 | [share_policy.json](../src/archscope/share_policy.json)、[design_data.py](../src/archscope/design_data.py)、[design_render.py](../src/archscope/design_render.py)、[design_export.py](../src/archscope/design_export.py) |
| 合成入力・回帰試験 | [Python](../tests)、[フロントエンド](../frontend/tests)、[24観点の確認箇所](12-review.md#review-system) |

## 開発ルール

- AI の担当は構造化した調査と関係候補の提案まで。描画と確定判定はツール側で行う。解析対象のコード、Terraform、AI が提案したコマンドを実行せず、AWS の構成を変更しない。
- Python 3.12 以上、型注釈、Ruff、mypy を採用する。TypeScript は strict、ESLint、Prettier を使う。`uv.lock` と `frontend/package-lock.json` をコミットし、依存追加時は利用条件と配布可否を確認する。
- `main` から短期の `feat/`、`fix/`、`docs/` ブランチを作る。コミットには `feat:`、`fix:`、`test:`、`docs:` 等と変更目的を記載する。タグは `vMAJOR.MINOR.PATCH`。保存形式には独立のスキーマ版と移行試験を設け、旧版・未知の版・破損時の挙動を確認する。
- 構造化ログには実行 ID、処理名、所要時間、件数、診断コードを記録し、認証情報、入力本文、生応答を含めない。

[MCP 接続](05-detail.md#diagram-mcp-tools)ではシステム構成図 Lv.2 の選択範囲に対し、仮 ID を使った配置案だけを受け付ける。操作、範囲、版、有効期限を検証する。提案の採用は利用者に限る。調査用 AI には描画命令を追加しない。

<a id="checks"></a>
## 変更後の確認

[CI の定義](../.github/workflows/test.yml)に沿った Windows PowerShell の実行例。通常試験では合成データとモックを使う。実 AWS の試験は分離し、明示した対象だけを扱う。初回の依存取得には通信が必要になる。

リポジトリのルートで Python を検査する。

```powershell
uv sync --frozen --python 3.12
uv run ruff check .
uv run mypy src
uv run python tools/diagnostic_contract.py
uv run pytest
```

診断コードの変更時は、日本語の説明・重要度・対処法と、MCP で許可する分類を別々に確認する。動的なコードは [出力処理](../tools/diagnostic_contract.py) の列挙も検査する。意図した変更だけを `uv run python tools/diagnostic_contract.py --write` で [比較用データ](../frontend/tests/diagnostic-contract.json) に反映し、差分をレビューする。通常の検査では再生成しない。パーサーを更新するときは [呼出互換の検査](../tests/test_iac_hooks.py) と [6例の新旧比較](18-refactoring.md#recheck) を併用する。

フロントエンドの CI は Node.js 24 を使用する。次の例もルートから実行する。

```powershell
Push-Location frontend
npm ci
npm run lint
npm run typecheck
npm test
npm run build
Pop-Location
```

ローカル起動用のビルドと更新判定用の記録をまとめて作る場合は、依存を導入した後、ルートで `uv run --frozen python -m archscope.frontend` を実行する。[Windows のセットアップ](../README.md#windows-start)でもこの処理を行う。

### ブラウザーでの動作確認

Playwright を Node.js から読み込めて Edge が利用できる環境では、ビルド済みの画面で以下を実行できる。実行時に `HISTORY_PORT` は設定しない。`--smoke` で小さな合成例の操作・保存・再表示に限定する。

```powershell
node tools/ui-benchmark.cjs --smoke --assets src/archscope/static
node frontend/tests/editBrowser.cjs
node frontend/tests/sourceBrowser.cjs
node frontend/tests/diagnosticBrowser.cjs
$env:ARCHSCOPE_BENCH_PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
node frontend/tests/resourceOutputBrowser.cjs
uv run --frozen python tools/project_smoke.py
uv run --frozen python tools/project_smoke.py --workflow
```

`UI_BROWSER` に `chrome` を指定すると Chrome でも実行できる。Excel の実ファイルを読み戻す検査には上記の Python 指定が必要。未指定の場合、対象はプレビューと出力要求まで。操作手順や履歴の仕様を変更するときは [工程8の検証範囲](18-refactoring.md) も参照する。

状態を持つ画面を変更したときは、応答を待たずに表示対象を切り替える場合も試す。旧応答の破棄、処理中の二重実行防止、失敗時の再取得と確定済みの結果を[同期の検証記録](10-benchmarks.md#checks-state)に沿って確認する。

1つ目のプロジェクト試験では設定・解析・図の保存に加え、標準入出力で MCP に接続し、計測中に切断してから手動編集と再接続を検証する。2つ目は合成の旧受注台帳で一覧・ソース・図・履歴を往復する。`--workflow --sources <固定抜粋の親ディレクトリ>` で[検証入力](10-benchmarks.md#complex-baseline)のハッシュを照合し、Formbricks と EC-CUBE を追加できる。比較元のビルドを測る場合だけ `--baseline` を加える。[比較方法と結果](10-benchmarks.md#checks-system)を参照。

編集とソース解析の単体操作はメモリー上の画面と模擬 API で確認する。ソース解析ではシーケンス図、候補の表示、定義元への移動、旧履歴の表示を確認する。プロジェクトの通し試験は一時フォルダーに合成入力と履歴 DB を作り、ループバック上でビルド済みの画面を操作する。通常の登録内容や認証情報は使わない。

[ソース解析の統合試験](../tests/test_application.py)は合成のフロントエンド、Express、IaC を一時フォルダーに作成する。起動コマンドは解析入力の文字列として扱う。Docker の実行や外部ネットワークは不要。

レビューには、変更に関係する試験結果、実行条件と未検証範囲を添える。[検証記録の例](10-benchmarks.md#checks-551a7d7)のように、通常試験と実通信、操作確認と性能測定を区別する。

<a id="guide-review"></a>
## Push 前の操作ガイド確認

毎回、Push する変更全体を対象に、次の順で確認する。複数のコミットをまとめる場合は、送信先の更新前と更新後の差分を見る。

1. **影響を判定する。** [操作ガイドの正本](ArchScope-Guide.html)と照らし合わせ、起動・更新、設定や既定値、画面の文言・配置、操作順、解析結果の読み方、出力・共有範囲、エラー時の復旧に変化があるか調べる。画面を変更しない実装でも、利用者が行う操作や結果が変われば更新対象とする。新版を配布するときはガイド内の対象バージョンと ZIP 名も確認する。影響がなければ手順4へ進む。
2. **影響する箇所を修正する。** 合成データで該当手順を実行し、本文、注意点、検索用の語句、練習用 ZIP を必要に応じて更新する。画像の表示や指示位置が変わった場合は該当画面を撮り直し、強調枠・番号・代替テキストを合わせる。画像と練習用 ZIP は単一 HTML に埋め込み、実データや認証情報を含めない。
3. **修正結果を確認する。** 単独の HTML をオフラインで開き、該当手順、検索、画像の拡大、練習用 ZIP を確認する。[画面を再ビルド](#checks)し、`uv run --frozen pytest tests/test_guide.py tests/test_frontend_build.py` と `uv run --frozen python tools/project_smoke.py` で、画面からも最新版を開けることを検証する。Windows 版を配布するときはガイドの修正後に [ZIP をビルド・検証](13-distribution.md#release-retention)し、同梱版と正本の一致を確認する。
4. **判定と根拠を残す。** レビューまたはコミット本文に対象の手順と修正・検証結果を記す。影響がなければ、その理由を記す。修正したガイドと配布物が Push 対象の差分に含まれることを確認する。

## 非対話出力と配布の検証

[操作ガイド](ArchScope-Guide.html)の正本は `docs/ArchScope-Guide.html`。フロントエンドのビルドで配信用にコピーする。Windows ビルドでは同じ正本を直接同梱し、一致を検査する。画面や文言の更新時は [Web 配信試験](../tests/test_guide.py)も実行する。埋め込みスクリプトを変更した場合は、改行を LF にそろえたスクリプト本文の SHA-256 を Base64 にして、[ガイド専用の CSP](../src/archscope/web.py) を更新する。ほかのページのスクリプト許可範囲は広げない。

フロントエンドをビルドすると Web 資産と非対話出力の JS が生成される。[CI の静的ジョブ](15-ci.md)、[Windows ビルド](13-distribution.md)、[規模試験](14-scale.md)は通常テストと別に行う。Windows の配布用 ZIP と SHA-256 は [GitHub Releases にのみ保管](13-distribution.md#release-retention)し、最新版を含む合計3版までを残す。展開後のファイル、`data`、その他のビルド出力、開発用仮想環境、実環境の情報はコミットしない。

実 AWS の検証は承認済みの読み取り用プロファイルと専用の照合用 IaC に限定する。例は `uv run python tools/aws_validation.py --profile PROFILE --account ACCOUNT --region REGION --limit 300 --iac PATH`。型の取得成否と照合件数のみ出力する。検証専用に作成するリソースは別途承認を得た範囲で、都度台帳に作成時刻・識別子・費用見込みを残し、使用後に全件削除して不存在を記録する。既存リソースは削除しない。
