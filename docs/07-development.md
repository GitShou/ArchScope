# ArchScope 開発規約 v0.4

ルートの AGENTS.md と本規約に従う。機能の対応状況を変更するときは、[実装状況](11-status.md)の基準コミットと対象範囲、[検証記録](10-benchmarks.md)の試験条件、[開発計画](03-plan.md#improvements)の残作業を照合する。モック試験と実環境試験は区別する。

- src/archscope 配下で adapters、analyzers、model、investigation、views、api、cli を分離する。frontend にReact、tests/fixtures に合成入力・正解データ、docs に仕様を置く。
- AIの担当は構造化した調査・関係候補の提案まで。描画は検証済みのモデルから行う。任意コマンド実行、対象コードの実行、AWS構成の変更は禁止する。
- Python 3.12以上、型注釈、Ruff、mypyを採用。TypeScriptはstrict、ESLint、Prettierを使う。uv.lock と package-lock.json をコミットし、依存追加時は利用条件と配布可否を確認する。
- main から短期の feat/、fix/、docs/ ブランチを作る。コミットは feat:、fix:、test:、docs: 等と変更目的を記載。タグは vMAJOR.MINOR.PATCH。保存形式には独立のschema_versionと移行試験を設ける。
- CIではルートで uv sync --frozen、uv run ruff check .、uv run mypy src、uv run pytest を実行。frontend では npm ci、npm run lint、npm run typecheck、npm test、npm run build を実行できるようM1・P1で整備する。
- 通常試験はモックと架空データのみ。実AWS試験は分離し明示した対象だけを扱う。構造化ログには実行ID、処理名、所要時間、件数、診断コードを記録し、認証情報・本文・生応答を含めない。
- 仕様変更時は同じ変更単位で仕様書、画面設計、対応台帳、正解データと試験を更新する。変更に影響する試験結果と未検証範囲をレビューに添える。
