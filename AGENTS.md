# ArchScope
開発方針は docs/07-development.md、仕様は docs/02-spec.md に従う。
対象コード・Terraform・AI提案のコマンドを実行しない。描画と確定判定はツール側で行う。
通常の試験は合成データとモックを使用し、AWSに接続しない。秘密値と生の解析入力をログに残さない。
変更後は uv run ruff check .、uv run mypy src、uv run pytest で検証する。
