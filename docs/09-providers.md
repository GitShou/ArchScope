# 優先度S 3.6　AI接続先の選択

## 起動と利用

以下は現行版の手順。[第8優先](03-plan.md#unified-connections)で起動区分の廃止と接続設定の統合を予定している。[第11優先の MCP 接続](03-plan.md#diagram-mcp)は図の調整用で、AI 解析の設定から独立して有効化する計画。

Web の初期状態では AI は無効。ヘッダーで起動環境を確認し、「AWS・AI 設定」で「AI による補助解析」を有効にして接続先を選ぶ。AWS の構成取得は別に指定する。プロジェクトの主対象と照合オプションは作成・編集と設定画面で共有する。現時点では保存だけで、自動照合は行わない。プロジェクト設定の JSON には AI の接続設定や追加の照合先を含めない。ローカル解析、プレビュー、履歴閲覧、再描画では AI プロバイダーに接続しない。

|起動環境|既定のAI|他の選択肢|確認方法|
|---|---|---|---|
|company（省略時）|Amazon Bedrock|モック|HTTPS疎通とSDKの認証情報取得。明示した場合のみ固定文のCountTokensで接続テスト|
|personal|Codex CLI|OpenAI API、モック|CLIはChatGPTログイン種別、APIは指定モデルの取得|
|両環境のモック|推定なし。モデル切替時はローカルの確認のみ|なし|AI通信なし。AWS取得の選択は独立|

起動環境は Web サーバーまたは CLI の `--environment` で指定する。環境変数 `ARCHSCOPE_ENVIRONMENT` を設定した場合は矛盾する引数を拒否する。Web リクエスト、テンプレート、対象リポジトリの設定では変更できない。会社の管理端末では管理側で `company` を指定し、端末のアクセス制御と送信ポリシーも適用する。

### 送信前の確認

1. 「プレビュー（通信なし）」で接続先、モデル、仮 ID と操作名を確認する。AWS と設計を照合する場合は、この後でスタック名、Plan、個別 ID を設定できる。自律調査の対象もここで絞り込める。
2. 実行時に画面から `preview_digest` を送る。サーバーは再解析し、資源、候補と根拠、取得済みの Git リビジョン、AWS 対象と上限、AI の接続先・モデル・調査設定・単価・要求した予算を再照合する。Bedrock の標準接続ではリージョンとプロファイルも照合する。
3. 不一致なら AWS の構成取得や AI 推論を始めずに停止する。設定と入力を確認して再度プレビューする。後から指定した照合用ノード ID とスタック ID は、全対象について取得開始前に検査する。

既存 API では照合値を省略できる。省略した場合や CLI の `--preview` と別の実行では、前回のプレビューとの一致を検査しない。

### 個人用

```powershell
uv run archscope-web --environment personal --repo examples/ai-demo --port 8767
uv run archscope generate --environment personal --check-provider
uv run archscope generate --environment personal --repo examples/ai-demo --preview
```

ブラウザーで [ローカル画面](http://127.0.0.1:8767/) を開く。サンプルには PutItem の候補が1件ある。「ログイン確認」はローカル CLI の状態だけを確認する。モックを選ぶと AI への送信なしで試せる。実推論は Web の実行ボタンまたは CLI の `--ai assist` で要求する。

- Codex CLI には事前に ChatGPT でログインする。API キーでログインしている場合は停止する。`--codex-model` 省略時は CLI の既定モデルを使う。推論は一時ディレクトリの読み取り専用セッションで行い、加工した情報を標準入力から渡す。ユーザー設定、フック、シェルツール、検索、サブエージェントを無効化する。対応オプションのない CLI では実行を中止する。認証情報や CLI の生出力は履歴に入れない。
- Windows では PATH 上の `codex.exe` を優先する。見つからない場合は、現在のユーザーに登録された Codex デスクトップ版のうち、標準の Program Files 配下に CLI がある最新版を使う。
- OpenAI API はサーバー側の `OPENAI_API_KEY` と、画面または CLI の `--openai-model` で指定したモデルを使う。送信先は `api.openai.com` に固定し、入力トークン計数と予算確認後に Responses API に構造化応答を要求する。`store` は `false`。API キーは画面や起動引数に入力しない。ChatGPT のログインとは別に課金される。
- どちらも Web の自律調査に対応する。タイムアウトは既定300秒、指定範囲は5〜900秒で、CLI は `--ai-timeout` で指定する。個人環境に会社のリポジトリや AWS プロファイルを指定しない。

### 会社用

```powershell
uv run archscope-web --environment company --repo examples/priority-s --port 8766
```

CLI では `--bedrock-profile`、`--bedrock-region`、`--bedrock-model`、`--bedrock-endpoint` を使う。接続先は個別指定、`AWS_ENDPOINT_URL_BEDROCK_RUNTIME`、リージョン標準の順に選ぶ。VPC Endpoint を利用する場合は社内の接続手順に従い、必要に応じて Client VPN に接続する。失敗時に公開先や別プロバイダーへ自動で切り替えない。

## 費用と送信範囲

通常の補助解析で送るのは仮 ID、操作名、根拠 ID、追加指示の分類など。原文や認証情報は送らない。[自律調査](08-priority-s.md)では許可した操作と、確認した引数構造や AWS の構成件数などの要約も使う。候補にない提案を採用しない。調査は最大10ラウンドで、通常補助のキャッシュを使わない。

Bedrock と OpenAI API には入力・出力単価（100万トークン当たり USD）と実行予算（USD）が必要。CLI は `--input-rate`、`--output-rate`、`--budget-usd` で指定する。Web の月額台帳はプロジェクトごとに UTC 月単位で集計し、保存済み上限と今回の指定のうち設定された小さい方を使う。両方が空欄なら月額上限はない。CLI の推論は Web の台帳に合算しない。

| 状況 | 回数と使用量の読み方 |
|---|---|
| 推論前 | 入力見積もりと最大出力から予算を確認し、Web では推論前に見積額を予約する。事前計数を行えばその呼び出しも試行回数に含む |
| 認証情報や予算の不足 | OpenAI API キー未設定なら試行0回。月額上限で拒否した推論は試行回数に含めず、新たな予約も残さない |
| 応答に使用量がある | 不完全な応答や提案の検証失敗でもトークンを記録し、設定単価で推定額を精算する |
| 推論開始後に使用量が不明 | 未取得を明示し、Web は未精算の予約額を保持する。前のラウンドで判明した分は別に表示する |
| Codex CLI | 推論の起動回数と CLI が報告したトークン数を表示する。USD には換算せず、契約残量や既定モデルの実名も取得しない |

履歴は起動環境で分ける。通常補助のキャッシュはプロバイダー、モデル、リージョン、接続先、プロファイル、候補と根拠などで照合する。再利用時は新たな推論を行わない。接続テストも推論は行わず、推論権限や料金を保証しない。

[Codex非対話実行](https://developers.openai.com/codex/noninteractive/) ・ [認証](https://developers.openai.com/codex/auth/) ・ [OpenAI API](https://developers.openai.com/api/docs/quickstart) ・ [入力トークン計数](https://developers.openai.com/api/reference/resources/responses/subresources/input_tokens/methods/count)

## 個人用Codexの再現試験

表は過去に個人用 Codex CLI と合成入力で得た実測値。`551a7d7` の[再レビュー](10-benchmarks.md)では外部 AI を呼び出さず、[プロバイダー試験](../tests/test_providers.py)で送信制限、予算拒否、通信断、応答不備、接続先変更を模擬した。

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

`tools/verify_applications.py` は、端末の一時領域にある `archscope-public` の保存済みアーカイブを使う。必要なファイルがなければ取得せずに停止する。公開版の PHP 4ファイルと合成例を一時領域で解析し、AWS セッション生成を禁止する。通常はモックを使い、`--live` 指定時のみ個人用 Codex を呼び出す。実行前後で静的な辺と診断を比較し、動的接続の宛先や稼働状況は未確定のまま残す。

## Bedrockの入力トークン見積もり

通常解析と自律調査ではCountTokensを既定で呼び出さない。送信前はテキストメッセージのJSONのUTF-8バイト数に512を加えた値を入力トークン数として仮予約する。これは余裕を見た概算で、費用の上限を保証しない。Webの月額台帳はConverse応答の使用量で精算する。プロジェクト設定でCountTokensを明示した場合は事前計数を必須とし、失敗時に推論を実行しない。

<a id="investigation-policy"></a>
## 自律調査のモデルと送信範囲

- Web での切り替えは今回の実行だけに適用する。切り替えるラウンドとモデルをプレビューで確認し、プロバイダー、接続先、リージョン、認証設定は維持する。調査が先に終了した場合、後段のモデルは呼ばない。失敗を理由に別の接続先へ切り替えない。
- 従量課金では1つの実行予算と月額枠を両モデルで共有し、各ラウンドで該当モデルの単価を使う。使用量が不明なときは確保した予約額を保持し、次の推論に進まない。Codex CLI のトークン数は金額に換算しない。
- 追加調査ではローカルで範囲を限定し、ハンドラー、関連する関数・メソッド・ファイルや、リポジトリ間の関係を再確認する。条件付き関係を調べる場合は該当するオプションを有効にする。モデルへの送信は仮 ID、定義済みの操作・分類・件数・真偽値に限る。ファイル名や行番号は手元の根拠表示に使う。
- 調査中に根拠が変わった場合、影響する提案は保存しない。調査対象を確認して再プレビューする。モックでは外部推論を行わず、切替を指定した場合に手元の操作とモデルの切替を確認できる。

[第5優先の比較試験](10-benchmarks.md#checks-p5)と[第7優先のソース解析試験](10-benchmarks.md#checks-p7)は、固定の正解集合と模擬応答を使った。実サービスでのモデル別の費用と精度は未測定。

### HTTP・DB・AWS SDK の未解決の呼び出し

通常の静的な調査候補が0件でも、自律調査では [API の経路](04-screen-design.md#source-analysis)から追加の候補を作成できる。メソッドとパス、またはサービス種別で絞った宛先がある場合に限り、関数、プロキシ、起動設定、対象の定義を端末内で再確認する。宛先がない場合、または候補が一度に8件を超える場合は新しい接続を推定しない。

追加の候補は AppApiTarget、AppDatabaseTarget、AppSdkTarget のいずれか。モデルに渡すのは仮 ID、固定の操作名、根拠や設定ファイルの件数、複数リポジトリにまたがるかなどの要約。URL、転送先ホスト、ファイル名、接続文字列、ソース本文は含めない。提案は該当する経路だけに「AI 推定」として表示する。却下された提案や解決前の競合は経路に追加しない。
