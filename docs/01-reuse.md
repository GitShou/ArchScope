# TemplateDiagramGenerator 実装調査と再利用判断

調査対象は C:\Project\AWS\TemplateDiagramGenerator の 0.2.0、コミット `67a76e54ac22ca821d32abf20eb5a26d58bd8f27`。[ArchScopeの依存定義](../pyproject.toml)でもこの版を固定している。台帳の入口と行番号は調査時の src/template_diagram_generator 配下を示す。

## 結論

ArchScope の CLI と Web は[共通の解析処理](../src/archscope/analysis.py)から[アダプター](../src/archscope/adapters.py)を経由して既存の解決器・関係解析・公開用変換を利用する。入力指定、コード解析、AWS照合、画面と出力は ArchScope 側で実装している。旧CLIの引数や出力との完全な互換性は保証しない。調査時にルートの LICENSE を確認できなかったため、利用・複製・配布の権限、依存ライブラリとアイコンの再配布条件は別途確認する。

## どこから情報を取り出すか

cli.py の main は入力解決 → analyze → public_model → build_views → render → _publish の順で処理する。重要な分岐は入力解決直後。models.Resource は properties と evaluated_properties を持つが、architecture.ArchitectureNode にはどちらもない。publication.py:324 の public_model は公開向けに参照やパスも加工する。既存 architecture.json だけでは Handler と環境変数の対応を復元できない。

1. [CloudFormation の解決処理](../src/archscope/cfn.py)と `resolve_terraform` から ResourceGraph を取得し、リソース・参照・スタックのID衝突を検査して統合する。
2. `semantics.analyze`、`public_model`、`architecture_json` で関係と所属を取り出す。評価済みの Handler と、宛先を一意に解決できた環境変数参照を元のグラフから取得する。
3. Lambda ごとの参照索引をコード操作の判定とAI候補の抽出で共用する。静的に追跡した `code_operations` と推定の `inferred` は別々に保持する。共有用の変換は[出力処理](../frontend/src/share.ts)で行う。

## 再利用台帳

|対象と入口|判断|実装で確認した点と変更内容|
|---|---|---|
|loader.py / TemplateLoader、expressions.py、foreach.py、resolver.py / _Resolver|拡張|位置付きAST、組み込み式、条件、参照の解決を利用。子スタックごとの入力を扱うため非公開の `_Resolver` を継承している。版の更新時は親子・兄弟・無効条件と自動探索の一致を再検査する。|
|terraform.py:112 / resolve_terraform|利用|ローカルモジュール、位置情報、sensitive判定を利用。4 MiB上限、UTF-8 BOM・CRLF対応、基準外パス拒否を維持。動的展開を全件確定としない。|
|terraform_aws.py:257 / project_properties|拡張|AWS型と既知属性を正規化。専用のHandler・環境変数変換はない。Lambdaの handler、environment[].variables とCloudFormationの Handler、Environment.Variables をアダプターで統一する。|
|cli.py / _resolve_inputs、config.py|設計を流用|ArchScope は独自にルートを検証し、両形式の結果を統合する。形式をまたぐ名前の一致だけで参照を解決しない。|
|models.py、dependency.py|利用|SourceLocation、Reference、ResolvedValue、循環検出を内部で利用。行不明はパスで示す。|
|semantics/ 配下|利用・追加|DNS、ルーティング、ネットワーク、イベント、監視、Step FunctionsのDynamoDB操作を既存ルールに委ねる。Lambda内部のSDK呼び出しは新規解析する。|
|architecture.py / Edge、Evidence、Membership|拡張|operation、根拠ID、所属軸、手動指定が既存。EdgeStatusは条件の有効性を示す。推定の確度と解析元を別に保持する。|
|publication.py、localization.py|一部利用|既存の公開用変換を利用。ArchScope が加えた名称、照合情報、AI候補を含む通常のJSONはローカル用。|
|views.py:141、renderers/graphviz.py、html.py|設計を参考|CLI の [Graphvizレポート](../src/archscope/report.py)と Web の[単一HTML](../frontend/src/standalone.ts)を別々に生成する。|
|cli.py / _publish|設計を流用|[CLI](../src/archscope/cli.py)で出力先を検査し、一時ディレクトリに生成する。HTMLを指定した場合はHTML、JSONの順でファイルごとに置換する。同時更新は保証しない。|
|リポジトリ探索、言語別AST、AI接続、送信制御、キャッシュ、draw.io|新規|ArchScope 側で実装。対応範囲は[詳細設計](05-detail.md)を参照。|

## 動作確認

以下は旧ツールの調査時の記録。ArchScope の試験条件と結果は[検証記録](10-benchmarks.md)を参照。

既存 .venv が参照するPythonが失効していたため、一時venvの .pth から既存 .venv/Lib/site-packages を参照した。既存 .venv/graphviz/Graphviz-14.1.0-win64/bin をプロセスのPATHに追加し、リポジトリ直下で `python -B -m pytest -q -p no:cacheprovider --tb=line` を実行。**84件成功、失敗・スキップともに0件**。実行前後の git status --short は空。新規仕様の動作はこの結果に含まない。

|維持する挙動|既存テスト（tests/ 配下）|
|---|---|
|構文、入力位置、解決|unit/test_loader.py、unit/test_resolver.py|
|スタック解決・否定条件|integration/test_cloudformation_analysis.py、test_limits_and_negative_rules.py|
|混在入力、モジュール、機密値、遠隔参照|integration/test_terraform.py|
|AWSサービス間の関係|integration/test_extended_service_rules.py、test_origin_groups_scheduler.py|
|出力、拡張設定、表示言語|integration/test_cli.py、test_examples.py、test_extensions.py、test_report_locale.py|

次に読む資料は[仕様書](02-spec.md)と[開発計画](03-plan.md)。
