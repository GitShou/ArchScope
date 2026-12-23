# TemplateDiagramGenerator 実装調査と再利用判断

対象は C:\Project\AWS\TemplateDiagramGenerator の 0.2.0、コミット `67a76e54ac22ca821d32abf20eb5a26d58bd8f27`。以下の実装パスは src/template_diagram_generator 配下を示す。

## 結論

新規CLIから既存パッケージの解析関数を呼ぶ薄いアダプターを作る。初期は対象コミットを固定し、既存CLIと公開JSONの互換性を維持する。移植やフォークは保守上必要になった時点で判断する。ルートにLICENSEは見当たらず、社内利用・複製・配布の権限を導入前に確認する。依存ライブラリとアイコンの条件も別途確認する。

## どこから情報を取り出すか

cli.py の main は入力解決 → analyze → public_model → build_views → render → _publish の順で処理する。重要な分岐は入力解決直後。models.Resource は properties と evaluated_properties を持つが、architecture.ArchitectureNode にはどちらもない。publication.py:324 の public_model は公開向けに参照やパスも加工する。既存 architecture.json だけでは Handler と環境変数の対応を復元できない。

1. resolve と resolve_terraform から ResourceGraph を取得し、ローカル専用の LambdaBinding に必要な項目だけ抽出する。
2. 同じグラフから semantics.analyze で既存の関係と所属を得る。ユーザー定義の関係もここで扱う。
3. コード解析の結果を新モデルに統合し、公開可能な項目を再選別する。旧ビューに渡す際は表示対象の関係だけ投影する。推定を旧モデルの confirmed に変換しない。

## 再利用台帳

|対象と入口|判断|実装で確認した点と変更内容|
|---|---|---|
|loader.py / TemplateLoader、expressions.py、foreach.py、resolver.py / resolve|利用|SafeLoader派生、位置付きAST、組み込み式、条件、参照の解決を保持。未解決の値は補完しない。|
|terraform.py:112 / resolve_terraform|利用|ローカルモジュール、位置情報、sensitive判定を利用。4 MiB上限、UTF-8 BOM・CRLF対応、基準外パス拒否を維持。動的展開を全件確定としない。|
|terraform_aws.py:257 / project_properties|拡張|AWS型と既知属性を正規化。専用のHandler・環境変数変換はない。Lambdaの handler、environment[].variables とCloudFormationの Handler、Environment.Variables をアダプターで統一する。|
|cli.py / _resolve_inputs、config.py|設計を流用|既に両形式の混在が可能。辞書展開による統合は形式間の参照解決を行わない。新CLIでは統合前にID重複を検出。非公開関数への依存を避ける。|
|models.py、dependency.py|利用|SourceLocation、Reference、ResolvedValue、循環検出を内部で利用。行不明はパスで示す。|
|semantics/ 配下|利用・追加|DNS、ルーティング、ネットワーク、イベント、監視、Step FunctionsのDynamoDB操作を既存ルールに委ねる。Lambda内部のSDK呼び出しは新規解析する。|
|architecture.py / Edge、Evidence、Membership|拡張|operation、根拠ID、所属軸、手動指定が既存。EdgeStatusは条件の有効性を示す。推定の確度と解析元を別に保持する。|
|publication.py、localization.py|拡張|既存の公開用変換・診断翻訳を利用。新しいコード由来の文字列、AI応答、送信内容には独立した検査が必要。|
|views.py:141、renderers/graphviz.py、html.py|段階利用|既存の概要・詳細・スタック図と検索を基準に、操作名、推定線、根拠表示、アイコンを追加。HTMLの自己完結性を維持する。|
|cli.py / _publish|設計を流用|一時ディレクトリで生成しHTMLを最後に置換。ファイル単位の置換なので、複数成果物の整合性は実行IDで確認する。|
|リポジトリ探索、言語別AST、Bedrock、送信制御、キャッシュ、draw.io|新規|既存の解析・描画パッケージから分離する。|

## 動作確認

既存 .venv が参照するPythonが失効していたため、一時venvの .pth から既存 .venv/Lib/site-packages を参照した。既存 .venv/graphviz/Graphviz-14.1.0-win64/bin をプロセスのPATHに追加し、リポジトリ直下で `python -B -m pytest -q -p no:cacheprovider --tb=line` を実行。**84件成功、失敗・スキップともに0件**。実行前後の git status --short は空。新規仕様の動作はこの結果に含まない。

|維持する挙動|既存テスト（tests/ 配下）|
|---|---|
|構文、入力位置、解決|unit/test_loader.py、unit/test_resolver.py|
|スタック解決・否定条件|integration/test_cloudformation_analysis.py、test_limits_and_negative_rules.py|
|混在入力、モジュール、機密値、遠隔参照|integration/test_terraform.py|
|AWSサービス間の関係|integration/test_extended_service_rules.py、test_origin_groups_scheduler.py|
|出力、拡張設定、表示言語|integration/test_cli.py、test_examples.py、test_extensions.py、test_report_locale.py|

次に読む資料は[仕様書](02-spec.md)と[開発計画](03-plan.md)。
