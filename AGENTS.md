# ArchScope
開発方針は docs/07-development.md、仕様は docs/02-spec.md に従う。
対象コード・Terraform・AI提案のコマンドを実行しない。描画と確定判定はツール側で行う。
通常の試験は合成データとモックを使用し、AWSに接続しない。秘密値と生の解析入力をログに残さない。
変更後は uv run ruff check .、uv run mypy src、uv run pytest で検証する。
Push 前に[開発規約の手順](docs/07-development.md#guide-review)に従い、操作ガイドへの影響を確認する。影響があれば正本を修正し、検証してから Push する。
Windows 配布 ZIP は最新版を含めて合計3版まで。更新時は[配布手順](docs/13-distribution.md#release-retention)に従い、`SHA256SUMS.txt` も同期する。
