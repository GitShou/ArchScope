# ArchScope 開発計画 v0.4

<a id="roadmap"></a>
## 次期開発の推奨順

第1〜4優先は [39ec492 からの実装と検証結果](10-benchmarks.md#checks-p1-p4)を反映した。第5優先は [AI 自律調査の検証結果](10-benchmarks.md#checks-p5)を反映した。第6優先は[プロジェクト管理とフィルターの検証結果](10-benchmarks.md#checks-p6)を反映した。次は第7優先。初期工程と旧優先順は実装経緯の記録として残す。

| 順位 | 開発テーマ | 概算人日 | AWS環境 |
|---:|---|---:|---|
| 1 | 構成図の品質改善 | 5〜10 | 不要 |
| 2 | IaC解析精度 | 7〜14 | 不要 |
| 3 | アプリ・インフラ統合解析 | 10〜18 | 不要 |
| 4 | ネットワーク・通信経路解析 | 7〜12 | 一部不要 |
| 5 | AI自律調査の高度化 | 8〜15 | Codexで可 |
| 6 | プロジェクト管理・操作性 | 5〜9 | 不要 |
| 7 | AWS実環境解析 | 8〜15 | 必要 |
| 8 | 設計書・出力 | 6〜12 | 不要 |
| 9 | 配布・運用・性能 | 5〜10 | 不要 |
| | **合計** | **61〜115** | |

人日は `7515e8a` 時点の概算。今回の修正を差し引いた再見積もりは行っていない。既存工程と重なるため過去の見積もりには加算しない。GitLab CI（A9）、[プロジェクトごとの AWS 実環境照合](#project-aws)、[AWS 5サービスへの対応（No.97〜101）](#aws-resource-coverage)はこの見積もりに含めていない。

- 第1〜6優先をオフラインで検証した。次は第7優先の AWS 実環境解析。AI の精度と費用の実測、実 AWS との照合、認証を伴う非公開 Git 接続は未検証。
- 承認済みの環境が用意できたら第7優先の接続・取得検証を先行し、照合や経路の誤判定を回帰試験に戻す。
- A9は静的解析と単一HTML生成を第8・9優先と並行し、差分比較、会社環境での追加調査の順に拡張する。

<a id="project-aws"></a>
## 追加計画　プロジェクトごとの AWS 実環境照合とコンソールへのリンク（設定の保存まで実装）

プロジェクトで照合先を設定して有効にすると、通常の解析で設計と AWS の実環境を照合し、リソース詳細から該当する実リソースを開けるようにする。

**第6優先での到達点**　プロジェクト作成・編集と[「AWS・AI 設定」](04-screen-design.md)で主対象と照合オプションを共有し、登録・再表示できる。取得方法の初期値は引き続きローカル解析。以下の 2 と 3 は第7優先の計画。

### 1. プロジェクトで照合先を設定する

- 「プロジェクト」の新規作成と「編集・更新」に「解析時に AWS と照合する」オプションを追加する。有効にすると AWS アカウント ID（12桁）、AWS プロファイル名、対象リージョンを設定できる。アクセスキーやセッショントークンなどの認証情報は入力・保存しない。
- 「AWS・AI 設定」と同じ接続設定を参照し、どちらから変更しても次回の対象を一致させる。通常の解析には保存済みの主対象だけを使い、編集中の値は反映しない。追加の対象は「AWS・AI 設定」で明示して選ぶ。
- オプションの初期値は無効とする。接続先を保存済みの既存プロジェクトも、利用者が有効にしたときだけ既定動作を変える。

### 2. 通常の解析で実環境と照合する

| 操作・条件 | 期待する動作 |
|---|---|
| 有効なプロジェクトで「最初の解析を開始」または「解析を実行」を選択 | 実行前に照合先のアカウント、プロファイル、リージョンを明示する。取得方法は「AWS と設計を照合」（`verify`）を既定とし、毎回「AWS・AI 設定」を開き直さずに取得から照合まで行う。 |
| 今回だけローカル解析を選択 | AWS には接続しない。次回の既定は実環境照合のままにする。 |
| 未設定または無効 | 従来どおりローカル解析を既定とする。手動での AWS 照合は引き続き利用できる。 |
| 設定保存・プロジェクト表示・履歴閲覧・図の編集 | このオプションによる AWS 接続は行わない。 |
| CloudFormation の設定反映後のローカル再解析・ローカルジョブの再開 | 実環境照合が有効でもローカル処理を維持する。 |
| 認証先のアカウントが不一致、プロファイルが無効 | その対象の構成取得を止め、設定の確認を促す。別のプロファイルへの自動切り替えは行わない。 |

- 通信なしプレビューと実行前の再照合を通常の解析手順に組み込む。対象・入力が変わった場合は取得前に再確認する。AI は別途有効にしたときだけ使用する。
- スタック名、Terraform Plan、個別の物理 ID は実行ごとに指定できる。指定がない場合は[既存の照合規則](08-priority-s.md)に従い、型と明示された物理名から一意に特定できるものを自動照合する。
- API 呼び出し上限とキャッシュ設定を引き継ぐ。取得済みの一覧を再利用した場合は取得日時を示して照合をやり直す。権限不足や取得失敗をリソースの不存在として扱わない。

### 3. リソース詳細から AWS コンソールを開く

- 選択した解析回の実 AWS 取得結果で実体を一意に特定でき、照合先と物理 ID が残っている場合に「AWS コンソールで開く」を表示する。対象は「存在確認」（`present`）と「設定変更」（`changed`）の2種類。リンク先は照合した実リソースの詳細画面とする。
- リンクの横に照合時のアカウントとリージョンを示し、ブラウザーのログイン先との確認を促す。リンクを開いても AWS アカウントの自動切り替えは行わない。
- サービスごとに許可した AWS コンソールの URL を使い、物理 ID または ARN、リージョンを適切にエンコードして別タブで開く。URL に認証情報やプロファイル名を含めない。
- 複数対象では選択中の対象に連動させる。Terraform Plan で複数の実体がある場合は、照合できた各インスタンスに個別のリンクを付ける。過去の結果を現在のプロジェクト設定で別の宛先に付け替えない。
- 「指定IDなし」「判定不能」、タグによる候補のみ、実体の競合・未取得、照合先が不明なスナップショットではリンクを表示しない。型ごとに詳細 URL の対応可否を[サービス台帳](../src/archscope/services.yaml)と照合し、正しい遷移先を作れない場合は物理 ID の表示に留める。共有用出力や単一 HTML にリンクを埋め込まない。

### 受け入れ試験

1. 異なる照合先の2プロジェクトで保存、再起動、切り替え、無効化を試し、設定と照合結果が混ざらないことを確認する。旧形式のプロジェクトを開いても AWS 取得を開始しない。
2. 模擬応答で、初回と再解析では保存済みの対象だけを照合し、ローカル指定時・閲覧時・ローカルジョブ再開時は AWS 呼び出しが0回になることを確認する。認証先の不一致、権限不足、部分取得、実行前の設定変更も試す。
3. 同じ論理名を持つ別アカウント・別リージョンのリソース、グローバルサービス、Plan の個別実体でリンク先を検査する。共有物にリンクが残らないことも確認する。実環境では許可を得た対象で、リンク先の実リソースと照合結果の識別子が一致することを確認する。

## 当初の開発方針

[実装調査](01-reuse.md)を基に[仕様書](02-spec.md)のF01〜F17を実装する。新規プロジェクトで進め、旧リポジトリには変更を加えない。最初の節目は、同じPythonコードを2種類のIaCに結び、根拠付きのPutItemをオフラインで再現すること。

## 工程と完了条件

工数は実装者1名、既存コードが利用可能な場合の暫定人日。社内審査や認証準備の待ち時間を除く。M2終了時に実績で見直す。

|工程|依存|成果物|受け入れ条件|人日|
|---|---|---|---|---:|
|M0 調査|なし|再利用台帳、仕様案、計画|既存84テスト成功。ここまで実施済み|済|
|M1 基盤 F01–02|M0|新規CLI、設定、探索、IaCアダプター、テスト用入力|利用権限確認後に依存版を固定。両形式単独・混在でノード、所属、参照を旧版と比較。T01–02合格|3–5|
|M2 最初の一機能 F03–06|M1|LambdaBinding、Python解析、公開JSON、簡易図|T03–05合格。AIなしで両形式のPutItemの起点と宛先が一致|4–6|
|M3 言語・操作拡張 F04–06|M2|JS/TS、全5操作、関数間追跡|T06合格。言語間で同じ操作分類になり、動的呼び出しを誤確定しない|5–8|
|M4 AI補助 F07|M2、統合試験はM3後|送信検査、preview、Bedrock、応答検証、SQLite、使用量|T07–09合格。合成データによる実API試験を別記録|4–7|
|M5 図と閲覧 F08|M3、M4|AWSアイコン、SVG、HTML、根拠表示|T10–11合格。日本語表示、ネットワーク遮断下でも閲覧可能|4–7|
|M6 基盤リリース|M5、A3|配布手順、サンプル、制限事項、回帰試験結果|全試験成功。実API未検証の場合はAI機能を試験版と明記|2–4|

M1〜M6単独の概算は **22〜37人日**。既存コードの利用権限が確認できない場合は既存実装の取り込みを保留し、独立した契約テストとコード解析から着手する。再実装分は別見積もりとする。

## 最初の実装単位

1. 新規プロジェクトに pyproject.toml、src/archscope、tests/fixtures、docs を用意。既存リポジトリの仮想環境や絶対パスへの依存を排除する。
2. tests/fixtures/orders に cfn/orders.yaml、tf/main.tf、backend/create_order.py、expected.json を作る。両形式で同じ役割のLambdaとテーブルを定義し、別々の実行設定を用意する。
3. 旧パッケージに依存するコードを adapters/tdg に限定。resolve → ResourceGraph → LambdaBinding の順にテストし、Terraformの変換後に環境変数の参照が残ることを最初に確かめる。欠落時は変換前のASTとReferenceを突き合わせる。
4. Pythonの環境変数取得、Table生成、put_itemを追跡。アダプターの外では共通IDのみを使う。2形式の比較はID文字列ではなく対応表で正規化した役割・操作・根拠の種類で行う。
5. 同一入力からSDK操作だけを除いた負例を追加。JSONと簡易図の両方で書き込み線が消えることを確認してM2を閉じる。

## 受け入れ試験

|ID|入力・操作|期待結果|
|---|---|---|
|T01|親子スタック、ローカルモジュール、両形式混在、同じ論理名|子の二重登録なし。異なるrootの同名を結合せず、重複root IDは設定エラー|
|T02|CRLF、動的for_each、無効条件、基準外リンク|改行差で結果が変わらず、未解決を表示。無効な通信や範囲外ファイルの取り込みなし|
|T03|ordersの正常系を形式別に実行|PutItemが各1本。Handler、TABLE_NAME、呼び出し位置へ辿れる|
|T04|IAM許可のみ、環境変数のみ、importのみ|全ケースで通信線0本。設定参照は残る|
|T05|同名Handlerが2つ、明示binding、競合する手動設定|曖昧時は警告。明示時は検証後に解決。競合時は自動確定なし|
|T06|4言語×5操作、別名、共通関数、循環呼び出し|基本20例の操作・方向が正解と一致。循環停止、未知の型では未解決|
|T07|off、preview、許可外ファイル、ダミー鍵、コメント内命令|offとpreviewのAPI要求0件。疑似送信先・成果物・ログ・キャッシュに鍵が出ない|
|T08|AI応答の架空ID、無関係な行、不正JSON、正しい候補|不正候補は棄却。根拠が部分的なら破線。独立検証できた場合のみverified|
|T09|同一実行、共通関数変更、上限到達、タイムアウト|再実行で追加要求0件。変更の影響先のみ再解析。障害時に静的結果を維持|
|T10|HTML特殊文字、日本語、長い名前、推定非表示|コード実行なし。ラベル欠落・アイコン重なりなし。推定線だけが消える|
|T11|入力順を変えて再実行、GraphvizなしでJSON指定|固定バージョンと同一キャッシュで時刻・利用量を除いたグラフが一致。JSON単独生成成功|

正解セットの余分な確定辺・欠落した必須辺をともに0件とする。実プロジェクトでの精度保証とは区別し、評価対象ごとに適合率、再現率、未解決数、実行時間、API使用量を記録する。CIの通常試験はモックを使い、実API試験では指定モデル・リージョン・許可範囲・上限を明示する。

## AWS実環境対応の追加工程

AWS管理ポリシー ReadOnlyAccess で必要な構成情報を取得できる前提とし、権限の事前調査・申請は工程外とする。上記22〜37人日は追加工程を除く。追加工数はA1後に見直す。

- A1（M1後） EC2・VPC・ALB・Auto Scaling・RDSの収集。対象範囲とページ分割をモックで検証する。
- A2（A1後） IaC照合。取得中断を削除と誤判定しないことを試験し、M5で実環境図と差分図を検査する。
- A3（A2、M4後、M6前） AI追加調査。対象外要求、重複、上限超過を遮断し、Bedrock利用不可でも照合結果を保持することを確認する。

## 製品版への拡張計画

M1着手時にプロジェクト・環境・リポジトリ・アカウント・リージョンをIDに含め、解析をCLIから分離する。後から変更すると履歴と編集の復元が難しくなるため、この契約を先にテストする。以下の工程は従来の22〜37人日に含まれない。P1とA1の試作後に見積もりを更新する。

|工程と依存|成果物|完了条件|
|---|---|---|
|P1 / M1後 F09–11|FastAPI、React、CLI、プロジェクト設定、進捗・中断|2リポジトリ×2アカウント×2リージョンで同名を区別。Git取得は明示時のみ。UIとCLIのJSONを比較。外部Originの操作を拒否|
|P2 / P1・A2後 F12|SQLite、履歴、JSON、比較画面|前回・任意の2件・環境・Git参照を比較。対象外と削除を区別。中断で前回結果を壊さない|
|P3 / A3・P2後 F13–14|自然言語の追加調査、費用表示、履歴とキャッシュ|10ラウンド、100回、1,000回、金額の各上限を個別に検証。再描画時のAPI呼び出し0件。秘密値を記録しない|
|P4 / M5・P2後 F15–16|ELK.jsとSVG、階層表示、編集、補正保存|20台の集約・展開、500件の操作性、再解析後の位置復元、根拠変更時の再確認を試験|
|P5 / P3・P4後 F11・15|サービス別・機能別ビューと解析器拡張|第8節の11ビューを検査。EC2付帯情報、コンテナ、サーバーレス、ストレージ、イベント、監視の順に対応表を更新。未対応型を欠落扱いしない|
|P6 / P5・M6後 F09・17|Windows実行ファイル、HTML、SVG、draw.io、JSON、PNG、Excel、PowerPoint|開発環境のないWindowsで起動し、オフライン閲覧、draw.ioの個別編集、CLI自動実行、秘密情報の除外を確認|

P1以降は[画面設計](04-screen-design.md)の操作シナリオを回帰試験に加える。全AWSサービスの個別対応は継続開発とし、リリースごとに取得・関係解析・描画の対応範囲を明示する。

## M4・P3のモデル選択試験

Claude Opus 5.5、Sonnet 5.5、Haiku 5.5が利用できる前提で、分類・通常解析・自律調査の振り分けを仕様書第4節と照合する。3種類の固定指定とAI無効も試験する。モデルID変更時のキャッシュ分離、モデル別の料金集計、予算超過前の停止をモックで確認する。

## 詳細設計の工程割り当て

[詳細設計](05-detail.md)・[非機能要件](06-quality.md)・[開発規約](07-development.md)を採用する。以下は各工程の完了条件に追加する。追加分を含む総工数は未確定。

|工程|実装と受け入れ試験|
|---|---|
|M1・P1|開発規約に従いAGENTS.md、ロックファイル、CIを整備。D03の検出・台帳で同名の非テンプレート、未対応型、二重登録を検査|
|M2〜M5・A2|D02の設定・コード・観測を分離し、SG許可だけで通信実績を生成しない|
|M4・P3|D04のモデル別見積もりと実績を記録。未設定単価、再試行、予算超過を検査|
|M5・P4|D01の境界、線、配色、配置保持を両テーマで確認。N01を合成データで測定し、未達項目は再計測|
|M6・P2|N02のエラー注入・中断・再開試験。正常な前回結果を保護し、未確認範囲から誤差分を出さない|
|M6・P6|N03を初回出力から適用。D05全形式で4段階の漏えい試験、Excelの7シート、PowerPointの可読性を確認|

## 初期実装時点の記録　Web統合

- P1・A1・A2　単一対象のAWS収集・物理ID照合をWebから実行可能。アカウント横断、ジョブ中断は未対応。
- M4・P3　送信候補プレビュー、モデルID・接続先・単価・実行予算、推定の区別とキャッシュを実装。実サービスでの試験、複数モデルの自動選択、月額上限、自律調査は未完。
- P2・P4　履歴保存と比較、表示名・コメントの保存を実装。位置調整・グループ化・推定の承認管理は未完。
- P6　WebのSVG・PNG・JSON出力を実装。共有用マスキングと編集可能なOffice形式は未完。ローカル確認用とする。


## 追加実装　複数対象・判定・出力

- P1・A2　ローカル複数リポジトリの統合、Webでの複数アカウント・リージョン照合と対象別の失敗隔離。Git取得と別リポジトリ間のコード追跡は未完。
- P4　推定判定の保存・復元、根拠変更時の再確認。位置調整・集約表示は未完。
- P6　Web版の図形編集可能なdraw.io、SVG、PNG、JSONについて共有レベルを実装。CLIとOffice形式は未対応。機密値検査は引き続き必要。

## 優先度S　3.1〜3.5とPHP

[実装台帳・制限事項](08-priority-s.md)を現行の進捗とする。上記「初期実装時点」の記載は履歴。

|項目|実装済み|追加検証・拡張|
|---|---|---|
|3.1|Web公式アイコン・階層・配線・通信ラベル。22ノードのマルチAZ例で確認|大規模な図と経路継承、他の描画形式|
|3.2|53型の収集とSDK定義照合|実AWS、個別サービス内部の詳細な関連付け|
|3.3|スタック・ARN・Plan・タグ・管理外候補・差分|複雑なTerraformアドレス|
|3.4|単一対象の調査ループ、指示分類、履歴、進捗、中断|対象API拡大、複数アカウントの調査、実モデルでの判定精度|
|3.5|用途別の3モデル切替と固定指定|モデル別の料金設定保持と実接続|
|M3|PHPを4言語目に追加。5操作を試験|現在の言語内での解析精度向上|

## 優先度S 3.6　AIプロバイダー

共通インターフェース、Codex CLI、OpenAI Responses API、モック、WebとCLIの選択、接続確認、利用量、送信制限を実装。会社設定の拒否、単価と予算、キャッシュ分離、タイムアウト、調査ループを試験。実サービス推論は別途検証する。 [接続先と検証範囲](09-providers.md)を参照。

## 優先度A　実用性向上の開発順

従来のAWS実環境工程A1〜A3と区別し、以下は「優先度A」の工程とする。合計46〜84人日は暫定見積もり。実装状況は[検証記録](10-benchmarks.md)で管理する。

|工程|人日|完了条件|
|---|---:|---|
|A0 公開検証基盤|2〜4|固定入力・正解セット・未解決診断の記録、同条件比較、回帰試験|
|A1 プロジェクト管理|4〜7|複数プロジェクト間の分離、設定保持、Git参照選択と更新|
|A2 実行管理|5〜8|ジョブの中断・再開、変更追跡、キャッシュと予算の境界試験|
|A3 IaC精度|5〜10|公開例の式、参照、型、反復、モジュールの改善をA0で再計測|
|A4 コード解析|8〜15|4言語の複数ファイル、DB・HTTP依存の正例・負例|
|A5 運用定義|6〜12|コンテナ・構成管理・スクリプト・CI/CDの静的解析と根拠|
|A6 図種|6〜10|11ビューを同一履歴から切替、再課金なし|
|A7 編集|6〜10|編集・復元・取り消しと再解析時の整合性|
|A8 規模検証|4〜8|公開例の回帰試験とN01の合成負荷試験。20回のp95を記録|

## 優先度Aの再評価（旧見積もり）

[実測結果と対象範囲](10-benchmarks.md)を更新。次はA3のTerraform Planとインスタンス添字の対応、A4の動的な設定参照とクラス解決、A2の依存単位での差分更新、A8の全条件負荷試験およびAI効果測定の順で進める。

## A0・A3・A4・A6 追加分（WordPress / Moodle）

|工程|実装済み|次の検証・拡張|
|---|---|---|
|A0 公開回帰|固定版2件を追加し11ケース。部分解析を区別し、子URL、主要5種、起動時の関係を検査|重複キーの修正版が公開されたら別の固定版で全子の解析を確認|
|A3 CloudFormation|S3 URL とローカルの照合、リージョンとスタック名、パラメータ入力、Conditions・Mappings の評価改善|追加リージョン、動的URL、リスト型の制約を検証|
|A4 起動時処理|UserData と cfn-init の静的な依存候補|間接参照の正例・負例を増やし、動的なスクリプトは未確定として扱う|
|A6 表示|無効の切替、スタック枠と絞り込み、接続線の統合とラベル衝突軽減|高密度な図で交差数とラベル重なりの変化を定量化|

実測値と受入条件は[検証記録](10-benchmarks.md)に集約する。従来のA3以降の残作業も継続する。

## 実用化に向けた優先順（過去の計画）

1. 詳細度4段階を追加。説明用の概要から全リソースまで、再解析せずに切り替える。
2. 自動配置を改善。入口・処理・データの整列、管理系分離、線とラベルの重なり軽減を進める。WordPress、Moodle、Retail Store で表示件数と描画を確認する。
3. Terraform の Plan、count、for_each、モジュール、tfvars による未解決参照の削減。
4. CloudFormation のスタック間参照、条件、SSM・Secrets Manager 経由の依存追跡。
5. 個人環境の Codex を合成入力で検証。送信対象と費用条件を事前確認する。
6. Python・JS・TS・PHP のフレームワークとリポジトリ横断の関連付けを強化。
7. AI による追加調査範囲、根拠・信頼度、効果比較を拡張。
8. 明示した検証対象で ReadOnlyAccess の照合、Bedrock 標準接続と Client VPN 経由の接続を検証。
9. 編集保存、再開、共有出力、配布、性能試験を整備。

各工程で正例・負例、既存操作、公開回帰を確認する。実接続の結果はモック試験と分けて記録する。

### 実装と検証の進捗

|順番|今回の到達点|残作業|
|---|---|---|
|1・2|4段階、機能層の整列、折れ線の経路分散、個別表示への移動を実装。3例で切替を確認|密集図の交差削減、AZの対称配置、用紙サイズに合わせた配置|
|3|モジュール単位のPlan照合、添字別の設定差分、静的件数とtfvars|複合式とインスタンス別の参照解決|
|4|空文字の明示、SSM・Secrets Managerの名前による設定参照|動的な名前、出力を複数段経由する参照|
|5|個人用Codexで通常推定、5操作、追加調査、模擬RDSを検証|実リポジトリでの費用と精度の比較|
|6|WordPress・MoodleのDBホスト、PDO、WordPress HTTP関数を合成例で検査|基盤とアプリ本体の統合検証、動的な環境変数、フレームワーク固有の解析|
|7|追加調査を4型拡張。SDK定義・モックで確認|AIによるクラス・関数・共通ライブラリの追加調査|
|8・9|送信前プレビュー・既存出力の回帰確認|対象アカウントと接続先を明示して実通信試験、編集保存と配布改善|

実通信に必要な情報はAWSプロファイル、対象アカウント・リージョン、許可する照会範囲、BedrockモデルID・上限予算・接続先。認証情報は設定資料に書き込まない。

### AWS環境がない期間の方針

実AWS・Bedrockは保留する。個人用Codex、合成コード、模擬SDK応答、ローカルの解析結果と描画検査を使用する。実通信の確認とモデルによる操作選択の確認は分けて記録する。次は実アプリの静的な参照と正解データを整備し、推定候補のあるケースでAIあり・なしを評価する。

## AWS環境を使わない開発順（実施記録）

1. WordPress 6.8.3、Moodle 5.0.3 本体の PHP を固定し、設定・DB・HTTP の行単位の回帰調査を加える。
2. PHP、JavaScript、TypeScript の SDK 候補と追加調査を拡張し、個人用Codexで検証する。
3. 未確定なIaC参照を根拠付き候補に絞り、確定関係への昇格を禁止する。
4. リポジトリ間の関連付けを強化し、曖昧な候補を負例で検査する。
5. 模擬AWSの件数・照合条件を増やし、実サービスを使わずに差分を測る。
6. 同じ入力で静的解析とCodex利用後を比較する。
7. 大規模図で表示の集約、検索、配置を検証する。
8. 編集内容の移行と配布方法を整備する。

### 実施状況と残作業

1〜6の初回検証を完了。公開13ケース、3言語の合成例、条件付きIaC、DNSの一意性、53型の模擬照合、個人用Codexの比較条件を[検証記録](10-benchmarks.md)に記載した。7は独立した接続群の配置と概要からの移動、8は編集JSONの移行とPython wheelの作成まで実装。

次は複数ファイルを経由する動的接続の正解データを増やし、共有先のある大規模図の交差とラベル重なりを減らす。Windowsの新規Python 3.12環境で固定依存とwheelの導入を確認済み。完全オフライン配布用の依存同梱は未対応。実AWSの取得・Bedrockの通常接続とVPC Endpoint接続は利用環境が整ってから実施する。

## 優先度A追加　A9 GitLab CIによる構成図の自動生成（計画・未実装）

目的は、解析対象のGitLabプロジェクトでコミットごとの構成図を生成し、レビュー担当者がArchScopeをインストールせずに確認できるようにすること。A5のCI/CD定義の解析とは別の工程として管理する。A9-1〜2はAWS環境を待たずに着手し、出力・配布の共通基盤として優先する。

|工程|実装内容|完了条件|
|---|---|---|
|A9-1 非対話HTML出力|Webの単一HTML生成処理をCLIから利用できるよう共通化。出力範囲、初期図種、Lv、出力先を指定可能にする。既存のJSON・Graphviz出力を維持する。|Webサーバーやブラウザーを起動せず1ファイルを生成。Chromeでオフライン表示、図種・Lv切替、検索、パン、ズームと共有時の情報制限を検証。|
|A9-2 Runner配布とジョブ例|依存とビルド済み画面を同梱したバージョン固定のLinuxコンテナを用意。社内レジストリへの配置と、既存のパイプラインに追加できるジョブ例を整備する。|クリーンなRunnerでCloudFormation・Terraformの両方を解析。MR、既定ブランチ更新、手動・定期実行で対象SHAと成果物を照合し、二重実行や過去の成果物の混入がないことを確認。|
|A9-3 差分レビュー|比較元のコミットを明示し、変更前後のノード・関係・診断の差分を要約。部分解析や基準データ欠落を区別する。|追加・変更・削除の正例と、取得失敗を削除扱いしない負例を試験。警告時の失敗はプロジェクトごとに選択可能。|
|A9-4 社内AWS・Bedrock連携|保護された実行経路に限り、GitLabのIDトークンとAWSの短期認証、ReadOnlyAccessによる照合、Bedrock推論権限、予算上限を検証する。|承認済みネットワークの社内Runnerから指定VPC Endpointへ接続。到達不能時は標準先へ切り替えず、静的結果と追加処理の失敗を区別する。|

### 推奨する初期運用

- Runnerがチェックアウトした対象コミットを `--repo "$CI_PROJECT_DIR"` で読み込む。初期対象は単一リポジトリ。GitLab URLからのクローン機能や、個人用Codexへのログインは不要。
- MRと既定ブランチの更新で静的解析を実行。手動とスケジュールも選択可能とする。解析対象のコード、Terraform、ビルドスクリプトは実行しない。信頼できない変更を処理するジョブにはAWSやAIの認証を渡さない。
- 初期配布先はGitLabのジョブアーティファクト。HTMLと件数・診断要約だけを明示して収集し、作業ディレクトリ全体や生のJSONは収集しない。成果物名にはコミットSHAを含める。閲覧権限・保持期間・最新成功分の保持設定を導入時に確認する。GitLab Pages公開やリポジトリへの自動コミットは既定で行わない。
- 共有範囲は初期設定で社内共有とし、構成を切り替えられる通常版は非表示リソースや定義元を含むため、閲覧先を制限できる場合に明示選択する。警告と生成失敗を区別し、失敗時に以前のHTMLを公開しない。
- 会社での追加調査は個人PCのClient VPN接続に依存しない。Runnerから必要なVPC Endpointへの経路、DNS、認証を別途確認する。実AWSがない期間は模擬応答で試験する。

### 現状と検証範囲

現行の `archscope generate` はJSON、`--dot` 指定時はGraphviz版の簡易HTMLを出力する。Windowsで examples/orders を `--environment company --ai off` により非対話実行し、5リソース・5関係のJSONを確認。GitLab Runnerでの実行、Linux配布、CLIでの対話型HTML生成は未検証・未実装。

参考　[ジョブ実行条件](https://docs.gitlab.com/ci/jobs/job_rules/) ・ [成果物の保存とアクセス制御](https://docs.gitlab.com/ci/jobs/job_artifacts/) ・ [コンテナによる実行](https://docs.gitlab.com/ci/docker/using_docker_images/) ・ [AWSの短期認証](https://docs.gitlab.com/ci/cloud_services/aws/)

<a id="improvements"></a>
## 次期改善項目と完了条件

全102項目のうちオフラインでの検証完了は67項目。未完了の35項目には、[プロジェクトごとの AWS 実環境照合](#project-aws)の残り2項目、[AWS 5サービスへの対応](#aws-resource-coverage)の5項目、実装済みで追加検証が必要な項目を含む。[推奨順と概算](#roadmap)に戻る。

### 第1優先　構成図の品質改善

完了条件　同じ入力・詳細度で配置を再現する。公開3基盤で交差数を比較し、ノード欠落・重なり・ラベル切れを検査する。

[同一入力での比較](10-benchmarks.md#checks-p1-p4)では、3基盤とも Lv.4 の交差数が減少した。ノード数は同じで、カード同士とラベルの重なりはなかった。交差が多い全件表示では絞り込みとミニマップを併用する。

- [x] AWS公式構成図に近い配置
- [x] 複数AZの対称配置
- [x] 通信方向を考慮した配置
- [x] インターネットからDBまでの流れを整理
- [x] 接続線の交差削減
- [x] 共通接続線の集約（[同じ依存先への矢印](02-spec.md#incoming-arrows)と経路の束ね方を検証）
- [x] ラベルの衝突回避
- [x] ノード名の折り返し
- [x] スタック枠とネットワーク枠の整理
- [x] 図種別の専用レイアウト
- [x] ミニマップ
- [x] 選択リソースの中央表示

### 第2優先　IaC解析精度の改善

完了条件　既知の参照と誤結合しやすい反例を回帰試験に追加し、解決不能時は理由を返す。[追加5サービス](#aws-resource-coverage)は CloudFormation と Terraform の両方で解析と描画を確認する。

#### CloudFormation

子・孫の設定、階層をまたぐ出力と参照、異なるアカウント・リージョンを誤結合しないことを確認した。実スタック取得の権限は第7優先で確認する。

- [x] 複雑なFn::Ifの解決
- [x] Fn::Sub・Fn::Joinの解決強化
- [x] ImportValue・Exportの関連付け
- [x] 複数階層のNested Stack参照
- [x] 動的なSSM・Secrets Manager参照
- [x] UserDataの追加解析
- [x] 未対応リソース型の削減

#### Terraform

ローカルモジュールを含む静的な展開と、添字を含む Plan の照合を確認した。評価できない式や展開の上限は診断に残す。[対応範囲](02-spec.md#p1-p4)を参照。

- [x] count・for_eachの個別リソース展開
- [x] 複雑なlocals・variablesの解決
- [x] 動的ブロック
- [x] モジュール間の依存関係
- [x] 複雑なPlanアドレスの照合
- [x] 条件式・関数の評価
- [x] 参照先が特定できない理由の詳細化

### 第3優先　アプリケーションとインフラの統合解析

完了条件　WordPress・Moodleの基盤と本体で、配置先・接続候補から両側の根拠へたどれることを確認する。

- [x] IaCとアプリケーションの配置先照合
- [x] EC2 UserDataからのデプロイ元特定
- [x] DockerfileとECS Task Definitionの照合
- [x] 環境変数のリポジトリ横断追跡
- [x] DB接続設定とAWSリソースの照合
- [x] URLとAPI Gateway・ALBの照合
- [x] 共通ライブラリ・ラッパー解析
- [x] フレームワーク固有解析
- [x] 複数リポジトリの役割推定

### 第4優先　ネットワーク・通信経路解析

完了条件　許可・拒否・情報不足の各例で経路を検査し、設定だけから通信実績を生成しない。

- [x] Security GroupのInbound・Outbound
- [x] Security Group間参照
- [x] Network ACL
- [x] Route Tableの継承
- [x] NAT・IGW経由の経路
- [x] VPC Endpoint経由の経路
- [x] Transit Gatewayの経路
- [x] VPC Peering
- [x] DNS解決関係
- [x] 通信可能性と通信実績の区別
- [x] 通信プロトコル・ポート一覧

### 第5優先　AI自律調査の高度化

完了条件　同じ正解集合で静的解析とAI併用を比較し、誤検出、未解決、費用と停止理由を記録する。

[現行の自律調査](09-providers.md#investigation-policy)では、調査開始前に指定したラウンドから同じ接続先の別モデルへ1回切り替えられる。固定正解集合で比較し、未解決、誤検出と費用を分けて記録した。[比較結果](10-benchmarks.md#checks-p5)はモックによる検証。実モデル別の精度・費用は未測定。

- [x] 未解決事項の一覧化
- [x] 調査計画の可視化
- [x] 関連ファイルの追加調査
- [x] クラス・関数単位の追加解析
- [x] 複数リポジトリ横断調査
- [x] AI推定の信頼度と根拠表示
- [x] 判断不能理由の表示
- [x] 推定結果の競合解消
- [x] 調査途中のモデル切り替え
- [x] 静的解析のみとAI併用の精度比較

### 第6優先　プロジェクト管理・操作性

完了条件　空の状態から作成・解析・編集・再表示でき、異なるプロジェクト間で設定や配置が混ざらない。

- [x] 引数なしでのツール起動（WindowsのSetup.batとStart.bat、Web版の --repo 省略）
- [x] 初回プロジェクト作成画面（ローカル選択・登録済み一覧・公開GitHub）
- [x] プロジェクトの作成・編集時に [AWS アカウント、プロファイル、対象リージョンと照合オプション](#project-aws)を設定・保存
- [x] 非公開 GitHub と会社モードのセルフホスト GitLab を HTTPS と Git Credential Manager で取得（合成リポジトリで確認。認証を伴う各環境での実機検証は残る）
- [x] Gitブランチ・コミット一覧
- [x] プロジェクトの複製・削除
- [x] 設定のエクスポート・インポート
- [x] 編集内容のサーバー保存
- [x] 複数ノード選択・一括操作
- [x] 解析済みプロジェクトのダッシュボード
- [x] **102. フィルターの一括操作**　構成図・リソース一覧の候補を全選択・全解除し、特定サービスをまとめて除外

[検証記録](10-benchmarks.md#checks-p6)に、初回登録から編集の再表示、同名での再登録、他の画面との競合、絞り込みの確認結果を記載した。

### 第7優先　AWS実環境解析の完成

完了条件　承認済み環境で型別に成功・取得不能・差分を記録し、両エンドポイントの選択と予算停止を確認する。

重複ページ、属性の競合、取得失敗と不存在の区別は[模擬応答で確認済み](08-priority-s.md)。下記の実環境試験は未完了。既存53型に加え、[追加5サービス](#aws-resource-coverage)についても型ごとに取得・照合を検証する。

- [ ] [照合オプションが有効なプロジェクトの初回解析・再解析](#project-aws)で、実環境との照合を既定で実行
- [ ] [照合済みリソースの詳細](#project-aws)から該当する AWS コンソールのリソース画面へ移動
- [ ] ReadOnlyAccessでの53型取得試験
- [ ] 各サービス内部の関連情報取得
- [ ] 複数アカウント・リージョンの検証
- [ ] 権限不足・API制限・一部取得失敗
- [ ] IaCとの自動照合精度測定
- [ ] Bedrock標準エンドポイント
- [ ] Client VPN経由のVPC Endpoint
- [ ] モデル自動選択・予算管理の実測
- [ ] 実AWSとIaCの差分図

### 第8優先　設計書・出力機能

完了条件　同一スナップショットから出力し、件数・印刷範囲・匿名化を形式ごとに検証する。

- [ ] Excelリソース一覧
- [ ] Excel通信要件一覧
- [ ] Excel設定差分一覧
- [ ] PowerPoint構成図
- [ ] PDF出力
- [ ] Word基本設計書
- [ ] A3・A4用紙サイズ対応
- [ ] 複数構成図の一括出力
- [ ] 編集可能なdraw.ioの高度化
- [ ] 共有HTMLでの匿名化を維持した詳細度切り替え

### 第9優先　配布・運用・性能

完了条件　クリーンなWindowsでの導入・更新と中断復旧を試験し、10万ファイルの時間・メモリ・差分結果を記録する。

- [ ] Windows実行ファイル化
- [ ] Python・Node.js不要の配布
- [ ] 完全オフラインインストール
- [ ] アップデート機能
- [ ] サーバー再起動後のジョブ復元
- [ ] ファイル単位の差分解析（HCL の補足参照と接続候補は再利用済み。変更リポジトリの IaC 基礎解析は全体を再実行）
- [ ] 10万ファイル規模の負荷試験
- [ ] キャッシュ管理・削除（解析結果の件数・容量制限は実装済み。利用者による管理が残る）
- [ ] ログ出力・障害調査機能（ジョブの構造化ログは実装済み。障害時の確認手順と診断情報の扱いを整備する）

<a id="aws-resource-coverage"></a>
## 第2・第7優先の追加計画　AWS 5サービスへの対応

第2優先の静的解析と描画は [12型で確認済み](08-priority-s.md#static-services)。第7優先の AWS 取得・照合・設定差分は未完了。以下のチェックは両工程が完了した時点で付ける。

`60c8080` 時点の[サービス台帳](../src/archscope/services.yaml)にある取得対象53型に、以下の型は含まれない。既存の SSM パラメータ名の参照、Step Functions と Scheduler の一部の依存関係、OpenSearch ドメインの表示は維持する。

### 実装項目と構成図で確認する関係

- [ ] **97. AWS Step Functions**　ステートマシンの定義から、タスクが呼び出す Lambda、DynamoDB、子ステートマシンなどを特定する。実行ロールへの参照と処理の呼び出しを区別し、動的な宛先は未解決の理由を残す。
- [ ] **98. Amazon OpenSearch Service**　ドメインと Serverless コレクションを区別する。ドメインの VPC、サブネット、セキュリティグループと、アプリケーションからの接続候補を表示する。名前だけで異なる型のリソースを結び付けない。
- [ ] **99. AWS Systems Manager（SSM）**　Parameter Store のパラメータと参照元、SSM ドキュメントと関連付け先の管理対象をたどれるようにする。パラメータは[名前・型などのメタデータ](https://docs.aws.amazon.com/systems-manager/latest/APIReference/API_DescribeParameters.html)のみ取得し、値の取得・復号やコマンド実行は行わない。
- [ ] **100. AWS WAF（WAFv2）**　ウェブ ACL、ルールグループ、IP セットと保護対象を関連付ける。ALB・API Gateway REST API などのリージョン別の関連付けと、CloudFront ディストリビューション側の指定を区別する。構成図では保護関係を通信経路と区別して表示する。
- [ ] **101. Amazon EventBridge Scheduler**　グループとスケジュールを識別し、実行条件、有効・無効、[起動先・実行ロール・失敗時の送信先](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-scheduler-schedule-target.html)を表示する。同名の別グループや既存の EventBridge ルールと混同しない。

### 初期対応するリソース型

| No. | CloudFormation | Terraform |
|---:|---|---|
| 97 | [`AWS::StepFunctions::StateMachine`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-stepfunctions-statemachine.html) | [`aws_sfn_state_machine`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/sfn_state_machine) |
| 98 | [`AWS::OpenSearchService::Domain`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-opensearchservice-domain.html) | [`aws_opensearch_domain`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/opensearch_domain) |
| 98 | [`AWS::OpenSearchServerless::Collection`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-opensearchserverless-collection.html) | [`aws_opensearchserverless_collection`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/opensearchserverless_collection) |
| 99 | [`AWS::SSM::Parameter`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-ssm-parameter.html) | [`aws_ssm_parameter`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/ssm_parameter) |
| 99 | [`AWS::SSM::Document`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-ssm-document.html) | [`aws_ssm_document`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/ssm_document) |
| 99 | [`AWS::SSM::Association`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-ssm-association.html) | [`aws_ssm_association`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/ssm_association) |
| 100 | [`AWS::WAFv2::WebACL`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-wafv2-webacl.html) | [`aws_wafv2_web_acl`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/wafv2_web_acl) |
| 100 | [`AWS::WAFv2::WebACLAssociation`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-wafv2-webaclassociation.html) | [`aws_wafv2_web_acl_association`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/wafv2_web_acl_association) |
| 100 | [`AWS::WAFv2::RuleGroup`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-wafv2-rulegroup.html) | [`aws_wafv2_rule_group`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/wafv2_rule_group) |
| 100 | [`AWS::WAFv2::IPSet`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-wafv2-ipset.html) | [`aws_wafv2_ip_set`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/wafv2_ip_set) |
| 101 | [`AWS::Scheduler::Schedule`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-scheduler-schedule.html) | [`aws_scheduler_schedule`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/scheduler_schedule) |
| 101 | [`AWS::Scheduler::ScheduleGroup`](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-scheduler-schedulegroup.html) | [`aws_scheduler_schedule_group`](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/scheduler_schedule_group) |

### サービスごとの完了条件

1. **静的解析**　両形式で同じ構成の合成例を作り、リソース型、件数、依存の向き、根拠を照合する。関連付けを独立した実体として二重計上しない。別アカウント・別リージョンの同名リソース、無効条件、解決不能な参照も試験する。
2. **構成図・一覧・出力**　サービス別のアイコンと分類を整え、主要な処理と接続先は Lv.3、関連設定を含む全体は Lv.4 とリソース詳細で確認する。共有用の図、JSON、単一 HTML で匿名化を維持する。SSM の値、ドキュメント本文や処理の入力データを履歴・ログ・出力に残さない。
3. **AWS 取得・照合**　型ごとに読み取り API、識別子、比較する属性を台帳に記録する。ARN や物理 ID で実体を確認し、[プロジェクト別の照合・コンソールリンク](#project-aws)の判定条件に合わせる。ページの重複、権限不足、API 上限、部分取得を模擬し、取得不完全時に不在を断定しない。
4. **検証記録**　既存53型の回帰試験を維持する。新規の型ごとに静的解析、描画、模擬照合、承認済み環境での実機確認を分けて[対応台帳](08-priority-s.md)・[検証記録](10-benchmarks.md)に残す。
