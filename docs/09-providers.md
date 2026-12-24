# 優先度S 3.6　AI接続先の選択

## 起動と利用

Webの通常解析はAI無効。ヘッダーに起動環境を表示する。「AWS・AI 設定」から「AI による補助解析」を有効にして接続先を選択する。AWSの構成取得は別設定。通常解析、プレビュー、履歴閲覧、再描画ではAIプロバイダーに接続しない。

|起動環境|既定のAI|他の選択肢|確認方法|
|---|---|---|---|
|company（省略時）|Amazon Bedrock|モック|HTTPS疎通とSDKの認証情報取得。明示した場合のみ固定文のCountTokensで接続テスト|
|personal|Codex CLI|OpenAI API、モック|CLIはChatGPTログイン種別、APIは指定モデルの取得|
|両環境のモック|推定なし、調査は停止|なし|AI通信なし。AWS取得の選択は独立|

起動環境の指定はWebサーバーまたはCLIの起動引数に限定する。環境変数 ARCHSCOPE_ENVIRONMENT を設定した場合は矛盾する引数を拒否する。Webのリクエスト、テンプレート、対象リポジトリの設定では変更できない。会社の管理端末では管理側でcompanyを指定し、会社の送信ポリシーも適用する。これは誤送信防止のためのアプリ内制限であり、利用者がプロセス設定を書き換えられる端末のアクセス制御を代替しない。

### 個人用

```powershell
uv run archscope-web --environment personal --repo examples/ai-demo --port 8767
uv run archscope generate --environment personal --check-provider
uv run archscope generate --environment personal --repo examples/ai-demo --preview
```

サンプルはPutItemの候補1件を含む。ブラウザで http://127.0.0.1:8767/ を開く。「ログイン確認」はローカルCLIの状態だけを確認する。「プレビュー（通信なし）」で仮IDと操作名を確認し、モックを選ぶとAI呼び出しなしで一連の処理を確認できる。実送信はWebの実行ボタンまたはCLIの --ai assist で開始する。

- Codex CLI はPATH上の実行ファイルを使用する。Windowsではcodex.exeを使用。事前にChatGPTでログインする。CLIがAPIキーでログインしている場合は停止する。--codex-model を省略するとCLIの既定モデル。--ai-timeout は既定300秒、5〜900秒。実行時は一時ディレクトリを使い、標準入力に加工済みの情報を渡す。対象プロジェクトを作業ディレクトリに指定しない。読み取り専用・一時セッションで、ユーザー設定、フック、シェルツール、検索、サブエージェントを無効化する。対応オプションのないCLIでは実行を中止する。認証情報やCLIの生出力は履歴に入れない。
- OpenAI API はサーバー側の OPENAI_API_KEY と --openai-model を使用する。送信先は api.openai.com に固定する。Responses APIの入力トークン見積もりと最大出力トークン数を使い、予算確認後に構造化応答を要求する。store は false。APIキーは画面や起動引数に入力しない。ChatGPTログインとは別の課金経路になる。モデルに入力トークン計数と構造化出力の対応が必要。
- 両経路とも自律調査はWebで利用できる。対象は未確定の対応SDK候補と明示的に追加したレビュー候補、または単一対象で照合した許可済みのAWS情報に限る。個人環境に会社のリポジトリやAWSプロファイルを指定しない。

### 会社用

```powershell
uv run archscope-web --environment company --repo examples/priority-s --port 8766
```

Bedrockは従来の --bedrock-profile、--bedrock-region、--bedrock-model、--bedrock-endpoint を使用する。個別指定、AWS_ENDPOINT_URL_BEDROCK_RUNTIME、リージョン標準の順で決定する。VPC Endpoint利用時はClient VPNに接続してからテストする。接続失敗時は公開先や別プロバイダーに切り替えない。

## 費用と送信範囲

- BedrockとOpenAI APIでは入力・出力単価（100万トークン当たりUSD）と実行予算（USD）が必要。モデル変更時は単価を見直す。接続テストでは推論を実行しない。
- Codex CLIは起動回数とCLIの報告トークン数を表示する。従量APIの料金には換算しない。既定モデルの実際の名称や契約残量は取得しない。自律調査は最大10ラウンド、タイムアウトは1回の呼び出しごとに適用する。
- 履歴は起動環境で分離。補助解析のキャッシュキーにはプロバイダー、モデル、リージョン、接続先などを含める。変更後の初回は旧キャッシュを再利用しない。候補の検証は共通で、対象外の提案を描画に採用しない。失敗時は静的結果と診断を残す。
- 個人用Codex CLIはChatGPTログインと examples/ai-demo の実推論を確認。既定モデル、キャッシュなし、1回。仮IDと操作名から PutItem の推定候補1件を受理した。記録上の使用量は入力9,053、出力39トークン。CLI側の指示なども含み得る。実リポジトリの精度・利用上限は未検証。tests/test_providers.py で会社環境の送信制限、予算、タイムアウト、プロバイダー別キャッシュ、調査、接続確認をモック試験する。運用開始前に合成例で実モデルの応答、権限と課金を確認する。

[Codex非対話実行](https://developers.openai.com/codex/noninteractive/) ・ [認証](https://developers.openai.com/codex/auth/) ・ [OpenAI API](https://developers.openai.com/api/docs/quickstart) ・ [入力トークン計数](https://developers.openai.com/api/reference/resources/responses/subresources/input_tokens/methods/count)

## 個人用Codexの再現試験

AWS環境は不要。プロジェクト直下で実行する。既定はモック。明示的に `--live` を付けると、個人用Codexの利用枠を消費する。実AWS・BedrockとOpenAI従量APIは利用しない。boto3.Session を試験中は無効化し、RDS試験の場合だけローカルの模擬応答に置き換える。Web履歴は一時DB、通常補助のキャッシュは既存の端末内DBを使用する。

```powershell
uv run --frozen python tools/verify_codex.py
uv run --frozen python tools/verify_codex.py --matrix
uv run --frozen python tools/verify_codex.py --live
uv run --frozen python tools/verify_codex.py --matrix --live
```

|個人用CLIの実測対象|実推論回数|入力 / 出力トークン|観測結果|
|---|---:|---:|---|
|合成例の初回通常推定|1|9,053 / 39|PutItemを推定|
|同一入力のWeb再試行2回|0|キャッシュ|承認・却下・保留への復帰を確認|
|コードの自律調査|2|18,143 / 76|inspect_source、PutItemの推定、complete|
|合成5操作|1|9,173 / 131|GetItem・PutItem・GetObject・PutObject・SendMessageを推定|
|模擬RDSクラスタ|2|18,078 / 53|describe_db_clustersを選択、メンバー2件を集計後にcomplete|

合計6回、入力54,447、出力299。初回のCLI試験分を含む。キャッシュとモデルの選択によって結果は変わる。モデルに渡すのは仮ID、操作名、調査の分類と許可した要約値で、ソース本文・生応答を渡さない。候補が一意でないS3バケット2個のケースは送信前に除外した。通常の推定は候補の妥当性確認に限定し、実通信の確定に使用しない。出力の件数や停止理由は実行ログで確認する。

### 個人用Codexの比較試験

tools/verify_applications.py は公開版から選んだPHP 4ファイルと合成例を一時領域で解析し、AWSセッション生成を禁止する。通常はモックを使う。--live の場合は個人用Codexを呼び出す。入力は仮IDと操作種別を含む構造化候補に絞り、実行前後で静的な辺と診断を比較する。動的接続の宛先や稼働状況は未確定のまま残す。会社のソースや認証情報を個人用の経路へ送らない。

WindowsではPATH上のcodex.exeを優先する。見つからない場合は、現在のユーザーに登録されたCodexデスクトップ版のうち、標準のProgram Files配下にCLIがある最新版を使用する。接続確認はログイン状態のみを判定する。未検出・ログイン未確認・タイムアウトを区別し、CLIの生出力を表示しない。

## Bedrockの入力トークン見積もり

通常解析と自律調査ではCountTokensを既定で呼び出さない。送信前はテキストメッセージのJSONのUTF-8バイト数に512を加えた値を入力トークン数として仮予約する。これは余裕を見た概算で、費用の上限を保証しない。Webの月額台帳はConverse応答の使用量で精算する。プロジェクト設定でCountTokensを明示した場合は事前計数を必須とし、失敗時に推論を実行しない。

## 次期の自律調査と検証

[実装状況 S-4〜S-6](11-status.md)では個人環境のCodex CLIで実推論を確認した。Responses API、Bedrock標準接続とClient VPN経由のVPC Endpoint接続は実通信未検証。会社環境で個人向け接続先に自動切替しない。

1. 未解決の接続ごとに調査目的、候補ファイル、必要な読み取り操作とその理由を表示する。
2. ツール側で許可した範囲からクラス・関数・関連リポジトリを追加調査する。AIが提案したコマンドを実行しない。
3. 推定ごとに根拠、信頼度、競合する候補を記録し、判断不能なら不足情報を表示する。静的解析の確定結果は保持する。
4. 再調査やモデル変更前に送信範囲、残ラウンドと予算を再確認する。中断・上限・取得失敗を区別し、途中結果を残す。
5. 同じ入力と正解集合で静的解析との差を測る。会社環境ではモデルID、選択結果、利用量と予算停止を接続先ごとに検証する。
