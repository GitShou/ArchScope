# ArchScope 開発版

ArchScope は CloudFormation、Terraform、アプリケーションのコードや設定を静的に読み取り、リソースと依存関係を構成図にします。手元のサンプルは AWS への接続や AI の利用なしで解析できます。

[Windows ポータブル版](docs/13-distribution.md) · [ソース版で起動](#windows-start) · [画面の使い方](docs/04-screen-design.md) · [共有前の確認](#sharing) · [実装状況・残課題](docs/11-status.md) · [関連文書](#documents)

以下のコマンド例は、特記がなければリポジトリのルートで実行します。

## Windows ですぐに使う

[ポータブル版 0.1.5 をダウンロード](releases/windows/ArchScope-Portable-0.1.5-win-x64.zip) · [SHA-256](releases/windows/SHA256SUMS.txt) · [起動・更新手順](docs/13-distribution.md)

Windows x64 では ZIP を右クリックして **「すべて展開」** を選び、展開先の `ArchScope` フォルダーで **`ArchScope.exe`** をダブルクリックします。ブラウザーが開きます。インストールや管理者権限は不要です。

履歴と設定は実行ファイルの隣の `data` に保存されます。終了は起動元で Ctrl+C を押します。ほかの人には、履歴を含まない配布元の ZIP を渡してください。

## 利用目的から選ぶ

画面上部の **「操作ガイド」** を選ぶと、作業中の画面を残して別タブで使い方を確認できます。Windows 版は 0.1.1 から同梱しています。ガイドの全20画面は 0.1.5 の合成サンプルで撮影しています。

[単独で使える操作ガイド](docs/ArchScope-Guide.html)（HTML、約5.5 MB）には、20枚の画面と練習用サンプルが入っています。GitHub から取得する場合はリンク先の「Download raw file」で保存し、ブラウザーで開いてください。

- ソースから使う場合は[ソース版の起動手順](#windows-start)を参照してください。Windows ポータブル版には Python・Node.js の個別インストールは不要です。
- 設計と実態を比べる場合は[プロジェクトの AWS 照合](docs/03-plan.md#project-aws)を有効にします。照合済みで詳細画面を特定できる実体だけ AWS コンソールを開けます。ブラウザー側のアカウントも確認してください。
- [解析の内訳](docs/04-screen-design.md#解析後の判断)で結果と未判定の候補を確認します。解析を補う場合は内蔵 AI、配置を調整する場合は[図の調整と MCP](docs/04-screen-design.md#diagram-workflow)を選びます。どちらも単独で使えます。
- [設計資料](docs/04-screen-design.md#design-download)では Excel、PowerPoint、PDF、Word と一括 ZIP を選べます。配布用の情報範囲を確認してから出力します。
- [GitLab CI](docs/15-ci.md)の静的ジョブは、対象のコードを実行せず、コミットごとに閲覧用 HTML と差分の要約を生成します。

## 図と解析結果の確認

- 構成図の「ミニマップ」で表示範囲を移動できます。カードを選んで「選択を中央に」を押すと、そのカードが見える位置に移動します。
- 「TF 個別展開」で、静的に判明した Terraform のインスタンスを個別に表示できます。
- Web 版の「ネットワーク」図では、対象の設定があるときに「通信経路」を開けます。SG・ACL の規則、経路、DNS と TCP・UDP の許可条件を確認できます。実通信は行いません。
- Web 版の[ソース解析](docs/04-screen-design.md#source-analysis)では、リポジトリ別の解析状況、前回から増減した接続、画面から API や DB までの呼び出し経路を確認できます。
- [5サービス12型](docs/08-priority-s.md#static-services)を含む65型で、AWS の一覧を取得して設計と照合できます。

[操作手順](docs/04-screen-design.md#inspect-diagram) ・ [対応範囲と制限](docs/02-spec.md#p1-p4) ・ [レビューと試験](docs/10-benchmarks.md#checks-p1-p4)

## オフライン解析

```powershell
uv sync --frozen
uv run archscope generate --repo examples/orders
uv run archscope generate --repo examples/orders --config examples/orders/architecture.yaml --snapshot examples/demo/snapshot.json --mapping examples/demo/mapping.json
uv run archscope generate --repo examples/orders --preview
```

- 既定はJSONのみ。HTMLも生成するには generate に `--dot "C:\Program Files\Graphviz\bin\dot.exe"` のように信頼できるGraphvizの絶対パスを追加します。出力は diagram-output。JSONだけの再実行では前回HTMLは更新されません。
- 設定を省略すると候補を再帰探索します。CloudFormation は渡されたパラメーターを反映し、親から特定できた子・孫を独立ルートから外します。Terraform は `module` ブロックのローカル参照を使い、コメント内の記述は無視します。動的な参照などで対象を特定できない場合は設定例のようにルートを明示してください。roots.path はrepo基準です。project、repository、environment、root IDは英字開始の英数字・下線・ハイフンで指定します。
- `edges` は設定上の依存関係も含みます。`code_operations` は Lambda ハンドラーを起点に Python boto3、JavaScript・TypeScript の AWS SDK v3、PHP の AWS SDK の GetItem、PutItem、GetObject、PutObject、SendMessage を検出します。
- `application` には、Lambda の定義がない Node.js アプリでも、対応する AWS SDK v2・v3 や DB の操作、API の処理フローが入ります。ローカル用の結果にはファイル名、API パス、nginx の転送先などが含まれます。
- Python の同じディレクトリ内のヘルパー、JS・TS の相対 import、PHP の静的な include・require は一部追跡できます。再代入などで呼び出し先を特定できない操作は確定扱いを避けます。実際の通信や権限は別途確認してください。
- 読み込みに失敗したルートを除外した場合は診断に記録します。警告時の非ゼロ終了には --fail-on-warning を指定します。

## AWS照合

CLI で AWS を照会する場合は --aws-account、--region、--profile を指定します。必要に応じて --max-api-calls を使用します。アカウント確認後に指定リージョンの[台帳](src/archscope/services.yaml)にある65型を取得します。Bedrock専用URLはこれらには適用しません。

--snapshot は保存済みJSONのinventoryまたはサンプル形式でのオフライン照合です。--mapping は生成済みnodesのキーから物理IDへの対応表。取得範囲が不完全または未対応なら不在と断定しません。比較対象は台帳とIaC側の両方で取得できた設定項目です。異なるアカウントや環境の対応表を混在させないでください。

## Bedrock Runtime と Client VPN

既定は --ai off。標準接続を使う場合は --bedrock-endpoint standard を指定してください。社内環境では先にClient VPNに接続し、Bedrock Runtimeのインターフェイスエンドポイントに表示されるDNS名を使います。以下のURLは架空の例です。モデルIDと100万トークンあたりの入出力単価（USD）は環境に合わせて設定してください。

```powershell
$env:AWS_ENDPOINT_URL_BEDROCK_RUNTIME = "https://vpce-0123456789abcdef0-example.bedrock-runtime.ap-northeast-1.vpce.amazonaws.com"
uv run archscope generate --repo examples/orders --preview
uv run archscope generate --repo examples/orders --ai assist --provider bedrock --bedrock-profile archscope --bedrock-endpoint $env:AWS_ENDPOINT_URL_BEDROCK_RUNTIME --bedrock-region ap-northeast-1 --bedrock-model $env:BEDROCK_MODEL_ID --input-rate $env:INPUT_USD_PER_M --output-rate $env:OUTPUT_USD_PER_M --budget-usd 1
```

構成取得用の --profile と --bedrock-profile は独立しています。VPC 接続先は --bedrock-endpoint に直接指定します。独自CNAMEと通常の公開ホスト名は対象外です。TLS証明書検証を維持し、通常はConverseのみを使います。任意のCountTokensも同じ接続先を使います。失敗しても公開先への切替は行いません。認証情報の取得元やVPNルーティングの制御は環境側で行います。

--preview は外部通信なしで候補を表示します。Python・PHP・JavaScript・TypeScriptで対応するSDK操作と一意の環境参照を照合します。--review-relations で条件付きIaC参照と動的PHP接続の確認を追加できます。確定済みの例は候補0件になります。通常の補助解析では固定指示に加え、送信元と宛先の仮ID、操作名、根拠ID、指定があれば追加指示の分類を送ります。自律調査で使う要約情報は[送信範囲](docs/09-providers.md)を参照してください。既定ではCountTokensを呼びません。送信前にメッセージのJSONのUTF-8バイト数に512を加えた入力トークン見積もりと最大出力1024トークンで予算を確認します。予算超過が見込まれる場合は送信を止めます。概算のため、早めに停止したり、実際の費用が予算を超えたりする場合があります。Webの月額予算は応答の使用量と設定単価で精算します。使用量不明の場合は予約額を残します。推定結果はinferredに分離し、検証済み候補のキャッシュはポータブル版で `data/assist.sqlite`、ソース版で `%LOCALAPPDATA%/ArchScope/assist.sqlite` に保存します。

### Bedrockの接続テストが502になる場合

「AWS・AI 設定」で Bedrock のリージョン、Runtime 接続先、専用プロファイルを指定します。

1. 「HTTPS疎通確認」は指定先のルートへ署名なしのHEADを1回送る。モデルID・単価は不要。403・404でもHTTP応答はあるが、Bedrockへの到達や認証成功までは保証しない。DNS、TLS、Proxy、Timeoutの表示に従って経路を確認する。
2. 「接続テスト」は既定でSDKが認証情報を取得できるかと、HTTPS応答を確認する。認証情報の有効性や推論権限は確認しない。Credentials・SSOなら認証情報とログイン期限を確認する。
3. 権限がありモデルが対応している場合だけ「CountTokens を使用する」またはCLIの `--bedrock-count-tokens` を指定できる。この場合は接続テストに固定文のCountTokensを使い、解析でも各推論前の計数に失敗すると停止する。どちらの確認でも推論や別の接続先への自動切替は行わない。

## 検証

実装 `551a7d7` の通常試験は Python 333件、フロントエンド72件の計405件が成功しました。Edge での操作・保存・再表示も別に確認しました。実 AWS、外部 AI、リモート Git、負荷試験はこの検証に含めていません。[実行手順](docs/07-development.md#checks)と[検証記録](docs/10-benchmarks.md#checks-551a7d7)を参照してください。生成物の再配布条件は確認が残っています。

## ローカルWebアプリ

<a id="windows-start"></a>
### ソース版のセットアップと起動（Windows）

ソース版では Python 3.12、Git、uv を使います。初回セットアップには依存取得の通信が必要です。

1. Git、uv、Node.js 24（npm同梱）をPATHに登録する。Python 3.12がない場合、uvの設定で許可されていれば初回に取得される。社内環境では事前導入を推奨する。
2. 初回と依存関係の更新後は **Setup.bat** をダブルクリックする。GitHub、Pythonとnpmのパッケージ取得先への通信が必要。完了表示を確認する。
3. **Start.bat** でローカルサーバーを起動する。ブラウザーが開かない場合は [選択画面](http://127.0.0.1:8765/) を開く。起動中は黒いウィンドウを残し、停止時は Ctrl+C を押す。
4. 「フォルダーを選択」で解析対象を選ぶか、ローカルフォルダー欄に絶対パス（例 `C:\project\MySystem`）または相対パスを入力する。エクスプローラーの「パスのコピー」で付いた二重引用符もそのまま貼り付けられる。プロジェクトIDは英字で始まる英数字・ハイフン・下線の60文字以内。入力例は `orders`。リポジトリIDは1件なら `main` のままでよい。「保存して開く」→「最初の解析を開始」を選ぶ。
   フォルダー選択中は保存を一時停止する。取り消すには Windows の選択画面を閉じるか、ブラウザーで「選択をキャンセル」を押す。ローカルのブランチ・コミット取得は任意で、Git 管理外のフォルダーも登録できる。
5. 次回は **Start.bat** だけで登録済みプロジェクトを開ける。初回確認には相対パス `examples/orders` も使える。外部連携はプロジェクトごとに有効にしたものだけを使う。

選択画面は `uv run archscope-web` でも利用可能。`--open-browser` でブラウザーを開く。Windowsのフォルダー選択にはWindows PowerShellとWindows Formsを使用する。Start.batでは別ドライブのローカル絶対パスも指定できる。ドライブ直下とUNCパスは対象外。`--workspace` を明示した場合は、絶対パス・相対パスともにその配下に限定する。登録一覧は起動フォルダー・環境・作業範囲の指定別に分かれる。従来の `--repo` での直接起動、デモ用スクリプトも利用可能。

### 登録したプロジェクトを管理する

一覧ではプロジェクト ID・リポジトリ ID と解析状況で絞り込み、最終解析日時、部分解析の有無、リソース数、履歴件数を確認できます。

- 「複製」はリポジトリの登録内容と設定を別の ID にコピーします。Git の再取得は行わず、履歴や図の編集は引き継ぎません。
- 「設定をエクスポート」で保存した JSON は「設定をインポート」で確認し、未使用の ID で登録します。フォルダーのパス、Git の接続先、AWS の主対象を含むため、受け渡し先に注意してください。AI 設定、追加の照合先、認証情報、履歴、図の編集は含みません。
- 「削除」で登録、設定、履歴、注釈、推定の判定、図の編集を削除します。元のファイルと取得済みの Git キャッシュは残ります。削除は取り消せません。

### 更新後も古い画面が出る場合

起動中のArchScopeをCtrl+Cで停止し、同じフォルダーで `git pull --ff-only origin main` を実行後、Start.batで再起動する。ソース版は起動時に画面のソースとビルド済みファイルを確認し、初回・変更時・欠損時にnpmで再ビルドする。ビルドに失敗した場合は起動を中止するので、Setup.batを再実行する。

ブラウザーをCtrl+F5で再読み込みする。新規プロジェクトを開き、ローカル入力が空の状態で「ローカルフォルダー（絶対パス・相対パス）」と「Git の接続先」が表示されることを確認する。「ローカル相対パス」のままなら、別フォルダーの旧サーバーが同じポートを使用していないかを確認する。GitLabのURLを公開GitHubの設定で送ると422になるため「社内 GitLab」を選択する。

### デモと手動セットアップ

この作業フォルダでは .\Start-Demo.ps1 を起動し http://127.0.0.1:8765/ を開きます。画面の「解析を実行」でサンプルを読み込みます。停止は起動元で Ctrl+C。別環境の初回セットアップには Node.js 24 と npm が必要です。

    uv sync --frozen
    cd frontend
    npm ci
    npm run lint
    npm run typecheck
    npm test
    npm run build
    cd ..
    .\Start-Demo.ps1

任意のローカルリポジトリでは .venv\Scripts\python.exe -m archscope.web --repo PATH を使用します。--config で入力設定、--snapshot と --mapping の組で照合用の保存済みデータ、--port でポート、--db で履歴ファイルを指定できます。通常の解析ボタンでは外部へ接続しません。AWS・AI 設定から別途実行できます。

履歴はポータブル版で `data/history.sqlite`、ソース版で `%LOCALAPPDATA%/ArchScope/history.sqlite` に保存します。機密情報を含み得るため社外共有は避けてください。履歴比較は同じ起動対象内でノード、比較対象の設定項目、関係、コード操作を比較します。部分解析を含む比較は行いません。通常・ローカル用の JSON には、選択した回の全対象が含まれます。注釈は含みません。[共有用の範囲](#sharing)も確認してください。ローカルのアプリは実行中のみ利用可能です。

### AWS・AI 設定

- 「解析時に AWS と照合する」を有効にしてアカウント ID、プロファイル名、リージョンを保存すると、初回から通常の解析でその主対象を照合します。画面に表示された対象を確認してください。AWS と AI の両方を省くときは「今回だけローカル解析」を選びます。追加対象を使う場合は「AWS・AI 設定」で個別に実行します。

通常起動では全プロジェクトを一つの一覧で扱います。[旧登録と履歴の移行・復旧方法](docs/05-detail.md#connection-migration)を確認してください。

    uv run archscope-web --repo examples/ai-demo --port 8767

[デモ](http://127.0.0.1:8767/)でも接続を明示して利用できます。[プロバイダー設定と送信制限](docs/09-providers.md)を参照してください。

#### AWS 接続の手順

1. 接続前に利用するAWSプロファイルを準備してください。会社のVPCエンドポイントを使う場合はClient VPNに接続します。画面ではプロファイル名だけを入力します。
2. ヘッダーの「AWS・AI 設定」を開きます。構成の取得とAI補助は独立に選べます。「設定を保存」で接続設定をプロジェクトごとに保存できます。再読み込み後は外部実行を無効に戻します。
3. 「取得方法」で「AWS から一覧取得」または「AWS と設計を照合」を選び、対象アカウント・リージョン・プロファイル・呼び出し上限を入力します。照合時はプレビュー後にスタック名やPlan JSONを指定できます。個別の物理IDやARNが自動照合より優先です。起動時のサンプル用マッピングは実AWSに適用しません。デプロイ済みのパラメータでローカル解析をやり直す場合は、[実スタックからの取り込み](#cfn-import)を使います。
4. Bedrock を使う場合はモデル ID、単価、予算、リージョン、プロファイルと接続先を指定してください。失敗時に別の宛先へ再送しません。
5. 「プレビュー（通信なし）」で対象と匿名化された候補を確認します。AWS から構成を取得する場合は「AWS を利用して実行」、Bedrock のみの場合は「Amazon Bedrock で実行」を選びます。通常のローカル補助解析で候補が0件なら「AIなしで解析を実行」と表示されます。実行前に照合対象、AI候補と根拠、Gitの取得版、接続先や予算などを再確認し、変更があれば処理を止めます。再度プレビューして確認してください。通常補助は候補0件またはキャッシュ利用時に推論しません。結果は「AWS 照合」、構成図の推定線、診断欄で確認できます。
6. 表示名とコメントは別テーブルに保存し同じ対象の過去・将来の表示に反映します。空欄を保存すると解除します。通常モードの図には表示名、通常JSONにはAWS取得結果や物理IDが含まれます。

### AI 自律調査

「AWS・AI 設定」で AI と「自律調査（単一対象）」を有効にし、プレビューで調査計画と未解決事項を確認します。ファイルと行番号から根拠をたどり、調査対象を絞れます。必要に応じて、同じプロバイダー内で別のモデルに切り替えるラウンドを指定できます。設定は今回の実行だけに適用されます。

「AI調査履歴」で実行内容、判断できなかった理由、停止理由を確認します。「AI 推定」で競合する推定を1件承認すると、同じ呼び出しのほかの候補は却下されます。複数の宛先があり得る場合は保留できます。承認した結果も推定として扱います。

[画面手順](docs/04-screen-design.md#investigation-ui) ・ [対象範囲と費用](docs/09-providers.md#investigation-policy) ・ [静的解析との比較](docs/10-benchmarks.md#checks-p5)

調査を中断して途中結果が保存されると、選択中の結果を維持したまま「解析履歴」に「部分」の付いた回が加わります。この回は履歴比較に使えません。外部接続を伴う再実行は「AWS・AI 設定」でプレビューからやり直してください。

Web版のBedrockとOpenAI APIでは、プロジェクトごとに月額予算を設定できます。応答から得たトークン数と設定単価で費用を見積もります。推定候補を採用できない場合も取得済みの使用量は計上します。使用量が不明な呼び出しは予約額を保持します。Codex CLIの使用量は金額に換算しません。[接続先と検証範囲](docs/09-providers.md)も参照してください。

## 複数対象での実行

    uv run archscope generate --repo examples/multi --config examples/multi/project.yaml --output diagram-output/multi
    .venv\Scripts\python.exe -m archscope.web --repo examples/multi --config examples/multi/project.yaml --port 8766

[設定例](examples/multi/project.yaml) の repositories にローカルのリポジトリを列挙します。path は --repo からの相対パスで、互いに包含しないディレクトリを指定します。id はプロジェクト内で一意にし、履歴を通して固定してください。roots のパスは各リポジトリ基準で、省略すると自動探索します。各入力を独立に解析して一覧・構成図を結合します。自動探索で解析対象が見つからないリポジトリがあっても、ほかに結果があれば部分解析として残します。すべて空なら入力先を確認してください。別リポジトリの同名ノードは自動接続しません。対応するハンドラー、配布元、環境変数や接続先が一意に決まるときは、リポジトリをまたぐ配置・接続の候補を表示します。詳細の根拠から双方のファイルと行を確認できます。

Web画面で「AWS 対象を追加」を押すと、アカウントとリージョンの組ごとに別のプロファイル・物理IDを指定できます。全体の構成API上限を残り対象数で割って順番に収集します。取得失敗時はその対象の割当枠を消費扱いとし「診断」に残します。照合結果と図の色は選択中の対象に連動します。CLIの実環境収集は単一対象です。

## AI 推定の確認

「AI 推定」で対象を選択すると、構成図の送信元に移動します。右欄の「判定」で未確認・承認・却下を選びます。追加の推定線は却下すると非表示になり、承認しても推定線として表示されます。静的解析で得た条件付きの関係は判定を変更しても残ります。通常JSONには却下した候補も判定とともに残ります。再解析時は同じプロジェクトで候補とその根拠が一致すれば判定を引き継ぎます。コードファイルの無関係な行だけを変更した場合も再確認になります。

<a id="sharing"></a>
## 共有出力

1. 「構成図」で共有する範囲を絞ります。**リソース一覧だけを絞り込んでも、共有内容は絞り込まれません。**
2. 「出力」で「出力範囲」を選び、共有用の3モードでは「共有内容を確認」を開いて件数、名前、接続を確認します。
3. SVG、PNG、DRAWIO、JSON、HTML のいずれかで保存します。DRAWIO は図形と接続を個別に編集できる XML です。図以外のタブで選べるのは JSON と HTML です。

|モード|範囲|
|---|---|
|通常・ローカル用|図は表示中の範囲。JSON は注釈を除く選択回の全対象。HTML は非表示のリソースや図の編集も収録|
|社内共有|論理名と種類を保持し、12桁以上の連続した数字は末尾4桁のみ表示。手入力の外部システム名・グループ名は概要図でも仮名化|
|社外共有|許可したサービス名と連番で仮名化。許可した操作名は残す|
|公開用|サービス名と接続に簡略化。条件付きと推定の区別は維持|

共有用の JSON と HTML はプレビューのノードと接続に限定されます。図からは接続関係や規模、設定変更を示す色などを読み取れます。従来の archscope generate の出力には共有モードを適用しません。非対話の archscope html は出力範囲を指定できます。

## 優先度Sのサンプル

    uv run archscope-web --repo examples/priority-s --port 8766

ブラウザで http://127.0.0.1:8766/ を開き「最初の解析を開始」を押します。AWS接続は不要です。[対応範囲・自動照合・AI調査・制限事項](docs/08-priority-s.md) を参照してください。

## 優先度Aの試用

`uv run --frozen python -m archscope.web --repo examples/orders --workspace examples` で起動し、ヘッダーの「プロジェクト」で multi/orders と multi/network を別々のリポジトリIDで登録できます。--workspace の既定値は --repo。解析を許可する親ディレクトリだけを指定してください。ブランチ・コミットの一覧取得やリモートからの登録・更新には Git が必要です。

[公開リポジトリの検証手順と実測値](docs/10-benchmarks.md) ・ [画面操作](docs/04-screen-design.md)

### 優先度Aのデモ

`uv run --frozen python -m archscope.web --repo examples/priority-a --config examples/priority-a/project.yaml --port 8768` でTerraform、Kubernetes、接続設定の3リポジトリを解析できます。サービスDNSによるリポジトリ間の候補は「データフロー」、添字とlocalsの依存は「ネットワーク」で確認できます。

### CloudFormation の複数スタックを試す

[公開検証の固定版と手順](docs/10-benchmarks.md)に従い、初回は `uv run --frozen archscope benchmark run --suite public`、再実行は末尾に `--offline` を付ける。WordPress と Moodle の基盤と本体を含む13ケースを実行する。

手元の WordPress リポジトリを開く場合は次の内容を roots.yaml として保存する。

```yaml
roots:
  - kind: cfn
    id: wordpress
    path: templates/aws-refarch-wordpress-master-newvpc.yaml
    region: us-east-1
    stack_name: wordpress
    parameters: {}
```

`uv run --frozen archscope-web --repo .\aws-refarch-wordpress --config .\roots.yaml` で起動する。Moodle はリポジトリを aws-refarch-moodle、id と stack_name を moodle、path を templates/00-main.yaml に変える。解析後に「CFn 解析条件」でリージョンやパラメータを変更できる。秘密情報は設定しない。

<a id="cfn-import"></a>
### 実スタックの設定で CloudFormation を再解析する

ローカルWebでテンプレートを解析した後、デプロイ時の値を使って条件分岐や構成を確認できます。リソースの物理IDや設定差分を調べる場合は「AWS・AI 設定」の照合を使います。

1. 「CFn 解析条件」→「実スタックから取得」を開きます。「AWS・AI 設定」の接続先を利用するか、アカウントID・リージョン・プロファイルを入力します。
2. 「スタック一覧を取得」を押し、名前の一部で絞り込みます。複数選択でき、「絞り込み結果を選択」で一致した分をまとめて追加できます。対象が見つからないときは「続きを取得」を押すか、スタック名を直接入力します。
3. ネスト構成は親だけを選び、「子スタックを再帰的に取得」をオンのまま「設定を取得」を押します。親子合計で最大200スタックです。
4. 取得結果で反映先と値を確認します。自動照合で決まらない場合は「反映先テンプレート」を選んでください。**一覧やほかの行のチェックを保ったまま再照合**します。AWS からの再取得は不要です。
5. 取り込む行だけをチェックして「解析条件に反映」を押し、内容を確認して「ローカル再解析」を実行します。変更した解析条件はページ内で保持します。AWS 側の設定は変更しません。

全項目が除外された場合は、行ごとの理由を確認してください。反映先が合っていても、AWS のパラメータ定義を取得できない場合や、型・許可値が合わない場合は値を取り込めません。機密項目や動的参照も除外します。[除外理由別の対処](docs/04-screen-design.md#cfn-results)と[取得時の API・上限](docs/08-priority-s.md#stack-reads)を参照してください。

### 構成図の詳細度

「システム」「AWS」の構成図で概要・論理構成・物理構成・全リソースを切り替えられます。概要のカードを選び、右側の内訳を押すと個別の定義に移ります。

| 見たいもの | 選ぶ表示 |
|---|---|
| AWS に加えて外部システム、オンプレミス、HTTP・DB 接続先、Kubernetes を含む全体像 | システム → Lv.3 物理構成 |
| AWS 内の主要サービス、VPC・サブネットの配置と経路 | AWS → Lv.3 物理構成 |
| セキュリティグループ（SG）、IAM、ルートテーブルや作成依存 | Lv.4 全リソース。必要に応じて「作成依存を表示」をオンにする |

システムと AWS の構成図では、**Lv.1〜Lv.4 のすべてで主要経路を左から右に自動配置**します。手動で固定した位置は維持します。

Lv.3 は両方の図で AWS 部分の表示粒度が共通です。例えば ALB から EC2 への転送先を特定できた場合は、リスナーとターゲットグループを経由する経路を一本の矢印で示します。矢印は解析で把握した関係を示し、実際の通信や到達性は保証しません。

EC2 などを選ぶと、関連付けを特定できた SG などを「配置・関連設定」から Lv.4 で開けます。Lv.3 では配置と主要経路を表示します。VPC やサブネットなど、枠だけで示されるリソースを個別に調べるには Lv.4 を選びます。[画面設計](docs/04-screen-design.md)・[検証記録](docs/10-benchmarks.md#physical-cfn-checks)も参照してください。

### 解析履歴の番号

「解析履歴」の番号は、既存分も含めてプロジェクトごとに #1 から始まります。別のプロジェクトを解析しても番号は飛びません。部分結果も1回と数えます。CLI や API で使う[内部 ID](docs/15-ci.md)は変わりません。

### 構成図からカードを一時的に隠す

構成図の **「非表示」** を開き、隠したいリソース名にチェックを入れます。種別やサービスでも選べます。たとえば「サービス」で S3 にチェックすると、今の図から S3 のカードとそこにつながる線だけが消えます。ほかのカードの位置、グループや集約の内訳は保たれます。

- 「候補を検索」は候補だけを絞ります。「全選択」「全解除」は開いている欄で検索に一致する全候補に作用します。複数の欄にチェックがある場合は、どれかに該当すれば非表示になります。
- 図のカードをクリックして詳細の「このカードを一時的に隠す」も使えます。Ctrl または Shift で複数選択した場合はまとめて隠せます。
- 図の上のタグを押すとその条件を外せます。「すべて再表示」で一時的な非表示を解除します。「図を編集」で保存した非表示は維持されます。
- 図の種類・詳細度・スタックを変えても条件は残り、切り替え先の図のカードに適用されます。集約カードは1枚として扱います。個々のリソースはリソース一覧から確認できます。

### 非表示にした相手も含めて接続をたどる

カードの詳細で **「このリソースと接続先に絞る」** を押します。例えば A → B ← C → D で B を隠していても、A を選ぶと別画面に A・B・C・D がすべて表示されます。右側の一覧には起点から最短で何段先かが表示されます。一覧を検索しても図のカードは消えません。

「元の図に戻る」または Esc で元の選択・配置・非表示条件に戻ります。共有 HTML はファイルに収録された範囲だけをたどります。[対象になる接続と操作手順](docs/04-screen-design.md#connected-resources)も参照してください。

### リソース一覧の絞り込み

一覧の「絞り込み」は構成図から独立しています。「リソース種別」と「リソース名」は選んだ候補を表示し、未選択ならその欄で絞りません。「サービス」は初期状態ですべて表示し、チェックを外すとそのサービスを除外します。「すべて解除」で一覧の検索と条件を戻せます。

### 複数のカードを編集する

集約表示を除く Lv.2 以降と専門図では、Ctrl または Shift を押しながらカードをクリックして複数選択し、ドラッグでまとめて移動できます。「図を編集」から一括で非表示・固定解除を行えます。グループ未所属のカードを2件以上選ぶとグループ化もできます。

登録プロジェクトの編集はローカルサーバーへ自動保存します。`--repo` で直接開いた図の保存先はブラウザーです。ほかの画面との競合などで保存できない場合は「未保存の編集を保存」でファイルに退避してから「編集を再読み込み」を押してください。[保存範囲と移行方法](docs/04-screen-design.md#filters)も確認してください。

### リソース一覧の並べ替え

初期表示では同じ種別のリソースをまとめ、種別内では名前の昇順に並べます。例えば `Web2` は `Web10` より先に表示されます。種別をまたいで名前で探すときは「リソース名」の列見出しを押します。同じ見出しを押すと昇順と降順が切り替わります。別の列を選ぶと昇順から始まります。

構成図の「非表示」と一覧の「絞り込み」にあるリソース名の候補も、一覧で選んだ列と並び順に従います。例えば一覧を名前の降順にすると、両方の候補も名前の降順になります。

### 依存元と依存先の見分け方

同じ宛先に3件以上の依存元があると、向きと種類がそろった線を途中でまとめます。例えば「×6」は、その矢印を共有する依存元が6件あることを表します。リソースをドラッグすると、位置に合わせて線と枠を引き直します。

リソースを選ぶと、直接つながる関係だけを強調します。青い一重枠が「依存元」、紫の二重枠が「依存先」です。両方の役割がある場合は両方のラベルが付きます。個々の関係は右側の「接続と根拠」で確認できます。

図の余白をクリックするか、詳細欄の × を押すと選択が解除されます。依存関係の枠とラベルは消え、束ねた矢印と件数は残ります。「影響範囲」では選択したリソースを調査の起点として維持します。

AWS環境がなくても[個人用Codexの検証手順](docs/09-providers.md)で、補助解析・自律調査・模擬RDS照会を確認できます。実推論は `--live` 指定時に限ります。

### 画面から API と配置先をたどる

1. Next.js の画面、Express のバックエンド、IaC が別のリポジトリにある場合は、同じプロジェクトに登録して解析します。対象のアプリやコンテナを起動する必要はありません。
2. 「ソース解析」→「API と呼び出し経路」でパスを検索します。例えば、`GET /api/users` が nginx で `/users` に書き換わる場合、転送先のサービス名・ポートと Express の待受を確認します。
3. 「処理フロー」「シーケンス図」で DB や AWS SDK の操作を追います。「仕様・配置の根拠」で OpenAPI、Docker、ECS・EC2 の対応を確認できます。実際の通信や稼働状況は別途確認してください。

経路が出ない場合は「リポジトリ・言語別の内訳と理由」と「診断」を確認します。動的な URL や同名の API が複数ある場合などは、接続先を絞り込めないことがあります。[対応範囲と制限](docs/02-spec.md#source-analysis)も参照してください。

### PHPアプリケーションをローカルで検証する

公開検証の初回実行後にリポジトリのルートから実行する。出力先は新規ディレクトリを指定する。Web用には関係を検出したファイルだけを複製する。対象のPHPは実行しない。

```powershell
uv run --frozen python tools/verify_applications.py
uv run --frozen python tools/mock_inventory.py
uv run --frozen python tools/application_demo.py wordpress-core "$env:TEMP\archscope-wp-demo"
uv run --frozen python tools/application_demo.py moodle-core "$env:TEMP\archscope-md-demo"
uv run --frozen archscope-web --repo "$env:TEMP\archscope-wp-demo" --port 8773
# 別の端末で起動する
uv run --frozen archscope-web --repo "$env:TEMP\archscope-md-demo" --port 8774
```

個人環境で実際にCodexへ匿名化した候補を送る場合のみ、verify_applications.py に `--live` を付ける。[検証記録](docs/10-benchmarks.md) と [AIの利用条件](docs/09-providers.md) を参照。

### Windowsでwheelを検証する

フロントエンドをビルド後、リポジトリのルートから実行する。固定したGit依存の指定を含むため、wheelと一緒に依存一覧も使用する。

```powershell
uv build --wheel --out-dir diagram-output/wheel
uv export --frozen --no-dev --no-emit-project --output-file diagram-output/wheel/deps.txt
uv venv --python 3.12 .venv-check
uv pip install --python .venv-check/Scripts/python.exe -r diagram-output/wheel/deps.txt diagram-output/wheel/archscope-0.1.5-py3-none-any.whl
uv pip check --python .venv-check/Scripts/python.exe
```

<a id="gitlab"></a>
### 会社のセルフホストGitLab

1. 必要に応じて社内VPNに接続する。GitLabで対象プロジェクトのHTTPSクローンURLをコピーする。例は `https://gitlab.example.co.jp:8443/group/team/orders.git`。
2. 非公開リポジトリは同じWindowsユーザーで、Git Credential Manager（`manager`）に認証を登録しておく。最初にPowerShellから次を実行し、会社指定の方法で認証してブランチを確認する。URLには認証情報を含めない。

   ```powershell
   git credential-manager --version
   git ls-remote --symref "https://gitlab.example.co.jp:8443/group/team/orders.git" HEAD
   ```

3. **Start.bat** でローカルサーバーを起動し、プロジェクト ID を入力する。「Git の接続先」から「社内 GitLab（セルフホスト）」を選択する。
4. HTTPSクローンURLと対象ブランチを入力する。初期値は `main`。必要ならコミットを固定し、「Git 取得・保存して開く」で登録してから解析を開始する。再取得は「編集・更新」から保存する。既存プロジェクトを開くだけでは更新しない。

接続先を限定する場合は起動前にPowerShellで以下を実行する。GitLabをサブパスに設置した場合はそのパスまで指定する。未設定時は画面で指定したHTTPS接続先を使用する。

```powershell
$env:ARCHSCOPE_GITLAB_URL = "https://gitlab.example.co.jp:8443"
.\Start.bat
```

取得時はWindowsの証明書ストアと登録済みのGit Credential Managerを利用する。対話認証、SSH、HTTP、リダイレクト、個人のGit設定によるURL書き換えや独自ヘルパーには対応しない。取得できない場合は社内CA、VPN、認証とブランチ名を確認する。社内のGit設定が必須なら、別途クローンした作業フォルダーを選択できる。取得したGit履歴と解析用ファイルはポータブル版では `data\sources`、ソース版では `%LOCALAPPDATA%\ArchScope\sources` に保存される。

<a id="公開github・社内gitlabのコミット指定"></a>
### GitHub・社内GitLabのブランチとコミット

「Git の接続先」で「公開 GitHub」を選ぶと匿名で取得します。「非公開 GitHub」と「社内 GitLab」は Git Credential Manager の登録済み認証を使います。GitHub の URL は `https://github.com/owner/repo` の形式です。URL にトークンやユーザー名を含めないでください。

1. 「ブランチ一覧を取得」で最大200件を確認し、対象を選びます。手入力もできます。
2. 「コミット一覧を取得」でそのブランチの直近最大50件から選ぶか、履歴内の完全な ID（SHA-1 は40桁、SHA-256 は64桁）を入力します。空欄なら取得時点の先頭を使います。
3. 「Git 取得・保存して開く」で解析用ファイルを取得します。「編集・更新」で取得済みの ID を確認できます。登録を開くだけでは再取得しません。SHA-256 のリポジトリには対応する Git が必要です。

ローカルフォルダーでも、独立した `.git` ディレクトリがある場合は履歴を閲覧できます。ブランチは切り替えず、未コミットの変更を含む作業ツリーを解析します。実際の GitHub・社内 GitLab での認証と取得は今回の検証対象外です。

Windowsで保存先のパスが長い場合、Gitの処理に一時フォルダーを使います。更新時にはミラーの複製に必要な空き容量を確保してください。一時フォルダーのパスも長い場合は、短いパスに変更するか、`--db` で履歴DBの保存先を短くしてください。別のDBを指定すると、表示する履歴や登録情報も切り替わります。

### 構成図を単一HTMLで開く

Web画面で解析結果を選び、「出力」→「通常・ローカル用」→「HTML」を押します。ダウンロードした archscope.html はブラウザーで直接開けます。JavaScriptが有効なブラウザーを使用してください。アプリの起動、外部CDN、AWS接続は不要です。

図の種類・Lv・スタック・検索やズームを切り替えられます。配置の編集は元ファイルを変更しません。変更を残すには「出力」からHTMLを再保存してください。履歴選択と履歴比較はありません。実スタックからの設定取得とローカル再解析は Web アプリで行ってください。

通常版は非表示のリソース、論理名、定義元、図の表示名も含むため取り扱いに注意してください。社内・社外・公開用では共有プレビューに含まれるノードと接続に限定し、表示の切り替えも制限します。単一 HTML から元の解析 JSON を取り出すことはできません。共有用の HTML に再出力メニューはありません。

<a id="documents"></a>
## 関連文書

| 確認したいこと | 文書 |
|---|---|
| 使える機能と今後の計画 | [実装状況と残課題](docs/11-status.md) · [開発計画](docs/03-plan.md#roadmap) |
| 解析と画面の動作 | [仕様書](docs/02-spec.md) · [画面設計](docs/04-screen-design.md) · [詳細設計](docs/05-detail.md) |
| AWS の取得・照合、AI の送信範囲と費用 | [優先度Sの実装範囲](docs/08-priority-s.md) · [AI接続先](docs/09-providers.md) |
| 品質の基準と確認結果 | [非機能要件](docs/06-quality.md) · [検証記録](docs/10-benchmarks.md) · [24観点のレビューと修正](docs/12-review.md) |
| 開発・保守の進め方 | [再利用の判断](docs/01-reuse.md) · [開発規約](docs/07-development.md) |

### モノレポ・旧式のアプリを確認する

再解析後に「ソース解析」で Next.js の画面と HTTP ルート、Compose の依存、PHP や Node.js の呼び出しと論理表を確認できます。保存済み Git の取得範囲を広げるには対象を明示的に更新してください。旧スナップショットは自動で置き換えません。[固定入力と検証範囲](docs/10-benchmarks.md#checks-p9)も参照してください。

### 既定の構成図を残して配置を試す

登録プロジェクトの構成図で「図を調整」を開きます。解析回ごとに作業用コピーがあり、選んだ操作だけをまとめて保存できます。再読込後も直前の適用を取り消せます。[選択と調整の手順](docs/04-screen-design.md#diagram-workflow)を参照してください。

### エージェントと構成図を調整する

1. 登録プロジェクトの「AWS・AI 設定」で「図の共有（MCP）」を有効にして保存します。内蔵 AI を有効にする必要はありません。
2. システム構成図の Lv.2 で「図を調整」を開き、共有するカードを選びます。「選択範囲を共有」を押して「接続情報」を開きます。カードは最大200件、範囲内の接続は1,000件までです。
3. 利用する MCP クライアントの標準入出力サーバーに、このリポジトリの Python 環境を指定します。実行ファイルは `.venv/Scripts/python.exe`、引数は `-m archscope.diagram_mcp --port 8765` です。ポートは画面の表示に合わせてください。環境変数 `ARCHSCOPE_MCP_TOKEN` には画面の一時キーを、そのクライアントの実行中だけ設定します。キーはプロンプト、履歴、リポジトリに残さないでください。
4. エージェントに整列や間隔の調整を依頼します。提出された案の操作と影響を確認し、残したい操作だけを選んで一括保存します。採用前なら破棄して再調整できます。終了時は「共有を解除」するか画面を閉じます。

共有するのは短命の仮 ID、分類、位置、固定状態と接続の分類・件数です。接続先のクライアントがこれらの情報を外部へ送る可能性があります。利用できる端末・送信先の範囲を確認してください。[共有の有効期限と操作範囲](docs/05-detail.md#diagram-mcp-tools)も参照してください。

### 用途ごとに図を保存する

「ソース解析」で経路を開いたら、ファイルと行番号から一覧へ、「図で確認」から構成図へ移れます。同じ画面で「ソース解析」に戻ると検索語と経路が残ります。「図を調整」も同じ解析回と表示範囲で開き直すと、前に選んだ図に戻ります。ページを再読み込みすると選択はリセットされます。[操作の比較](docs/10-benchmarks.md#checks-system)も参照してください。

「図を調整」から「複製・過去の図から引き継ぐ」を開くと、「移行説明」と「障害調査」などを独立して保存できます。選択したカードには、その図にだけ表示する役割名を設定できます。再解析後は過去の図を選び、引き継ぎのプレビューで追加・消失・変更を確認してください。[引き継ぎの判断基準](docs/05-detail.md#diagram-proposals)と[比較試験の結果](docs/10-benchmarks.md#checks-p12)も参照してください。
