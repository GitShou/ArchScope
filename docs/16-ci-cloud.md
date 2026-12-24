# GitLab の保護ジョブで AWS 照合と Bedrock 判定を追加する

[A9-4](03-plan.md#gitlab-ci) の[ジョブ例](../tools/gitlab-cloud.yml)は、[静的解析ジョブ](../tools/gitlab-ci.yml)とは別に実行する。初期状態では追加ジョブを設定しない。静的な HTML の作成に AWS もモデルも不要。追加ジョブは既定ブランチの保護された実行に限り、同じコミットを再解析して集計結果をジョブログへ 1 行だけ出す。元の HTML や解析履歴は変更しない。

## 導入前の確認

1. 承認された社内 Runner を対象プロジェクトに限定し、保護ブランチ専用にする。ジョブ例のタグは `archscope-protected`。CI 定義・イメージ・Runner 設定を変更できる人を制限する。レビュー済みの固定リビジョンからジョブを読み込み、`ARCHSCOPE_IMAGE` に [ビルドしたイメージ](../tools/ci.Dockerfile)のダイジェスト付き参照を設定する。Runner のホスト資格情報や個人用プロファイルをマウントしない。
2. GitLab の既定ブランチを保護し、保護変数の設定者とパイプライン変数の上書き権限を制限する。MR やタグに追加ジョブや保護変数を渡さない。保護ジョブでデバッグトレースを有効にしない。タグ名と環境変数照合だけでは Runner の信頼性は保証できない。
3. AWS 側で [GitLab OIDC の信頼設定](https://docs.gitlab.com/ci/cloud_services/aws/) を用意する。発行元は自社 GitLab、ジョブ例の audience は `sts.amazonaws.com`。ロールの信頼ポリシーでは `sts:AssumeRoleWithWebIdentity` を選び、対象の `aud` と `sub` を完全一致で制限する。標準形式の subject は `project_path:group/project:ref_type:branch:ref:main`。実際のプロジェクトと既定ブランチに合わせて置換する。GitLab.com で利用できる追加の `project_id` 等の条件を自社 GitLab で利用できると仮定しない。CI 側のプロジェクト ID 照合は IAM の信頼条件と併用する。
4. 指定ロールの権限は照合対象・リージョン・許可するモデルに絞る。照合には必要な列挙・参照権限を、推論には [CountTokens と InvokeModel](https://docs.aws.amazon.com/service-authorization/latest/reference/list_bedrock.html) を設定する。推論先の VPC エンドポイントポリシー、ロール側の接続元制約、DNS と TCP 443 の到達性も確認する。通常の IAM キーや個人 PC の VPN に依存しない。
5. 社内 Runner から指定リージョンの STS と必要な照合用サービスの標準 DNS 名を解決できるようにする。これらをプライベート経路に限定する場合は、ネットワーク側でプライベート DNS と送信経路を制限する。Bedrock Runtime は指定の VPC エンドポイント固有の名前だけを使用する。AWS 商用パーティション向けの例。

両ジョブの [`inherit:default`](https://docs.gitlab.com/ci/yaml/#inheritdefault) を無効にし、共通定義の ID トークン、フック、サービスを引き継がない。共通の Runner タグも継承しないので、必要な場合は各ジョブに指定する。プロジェクトやグループの CI/CD 変数は別途管理し、静的ジョブにも届く資格情報を設定しない。

## 設定

以下は GitLab CI/CD の**保護変数**に置く。ID トークンはジョブの `id_tokens` で都度発行し、固定変数やファイルに保存しない。項目の値をリポジトリ・成果物・診断ログに書かない。

|変数|指定条件と意味|
|---|---|
|`ARCHSCOPE_CI_MODE`|`verify` で AWS 照合、`bedrock` で候補判定、`both` で照合に成功した後だけ候補判定。未指定時は無効|
|`ARCHSCOPE_CI_PROJECT_ID`|承認した GitLab の数値プロジェクト ID|
|`ARCHSCOPE_CI_ACCOUNT`、`ARCHSCOPE_CI_REGION`|12 桁の対象アカウントと単一リージョン|
|`ARCHSCOPE_CI_ROLE_ARN`、`ARCHSCOPE_CI_PROFILE`|対象アカウントの専用ロール ARN とジョブ専用の識別名。識別名は STS のセッション名として使用。2〜64 文字の英数字および `_@+.-`。`default` は不可。既存の AWS プロファイルは読み込まない|
|`ARCHSCOPE_CI_API_LIMIT`|照合時に必須。1〜1,000 回。GetCallerIdentity を含む取得 API の上限。短期認証用の STS 呼び出しと Bedrock は別枠|
|`ARCHSCOPE_CI_BEDROCK_ENDPOINT`|判定時に必須。`https://vpce-<ID>-<識別子>.bedrock-runtime.<リージョン>.vpce.amazonaws.com` 形式で指定。標準先・別リージョン・任意のパスを拒否|
|`ARCHSCOPE_CI_BEDROCK_MODEL`|判定時に必須。CountTokens と Converse が使えるモデル ID。英数字と `._:-`、先頭は英数字、最大 255 文字。モデル ARN は対象外|
|`ARCHSCOPE_CI_INPUT_RATE`、`ARCHSCOPE_CI_OUTPUT_RATE`|判定時に必須。各 100 万トークンあたりの USD 単価|
|`ARCHSCOPE_CI_BUDGET_USD`|判定時に必須。1 ジョブの推論上限額。単価と予算は正の十進数、小数点以下 6 桁まで|

## 実行と失敗時の扱い

ジョブは保護された既定ブランチの push、手動の web、スケジュールが対象。[静的ジョブと共通の検査](../src/archscope/ci_checkout.py)で HEAD と `CI_COMMIT_SHA`、追跡中・未追跡・無視対象の残存ファイルを確認し、インストール済みのパッケージから次のコマンドを起動する。完全なチェックアウトを使用し、差分比較用のファイルや生成物は解析中の作業ツリーに配置しない。

~~~sh
python -I -m archscope.ci_cloud --repo "$CI_PROJECT_DIR"
~~~

[コマンド](../src/archscope/ci_cloud.py)は保護状態・プロジェクト・対象フォルダーを再確認し、チェックアウト先のコードやビルドを実行せず静的に解析する。指定不足、部分解析、空のグラフでは外部処理を始めない。GitLab ID トークンは指定したリージョンの STS にのみ渡す。ローカル判定は JWT 形式の確認までで、署名・有効期限・信頼条件は STS が検査する。取得したロール名・アカウント・セッション名も照合する。

- 照合と判定は別々の [15 分の短期セッション](https://docs.aws.amazon.com/STS/latest/APIReference/API_AssumeRoleWithWebIdentity.html) を使用する。照合ではセッションポリシーに `ReadOnlyAccess` を指定する。この設定だけでロールに新しい権限は付与されない。判定では `bedrock:CountTokens` と `bedrock:InvokeModel` に限定し `aws:SourceVpce` も指定する。既存の AWS 認証、Bedrock の環境変数トークン、自動的な別アカウント・別接続先への切り替えは使わない。
- 判定に渡すのは匿名化した候補の識別子、操作種別、根拠 ID のみ。候補がなければ理由を返す。CountTokens と最大出力 1,024 トークンの見積額が予算を超えたら推論を送らない。実測用量が得られれば入力・出力トークン数と見積費用を記録する。送信後の障害は用量不明として扱う。上限は入力単価に基づく推論の事前判定で、月間累計、ネットワーク料金、ジョブ再実行分を含まない。
- 成功時の終了コードは 0。判定できない場合や追加処理の失敗時は 2。標準出力には状態、固定の理由コード、照合結果別の件数、取得回数、推論件数・用量を出す。生のインベントリ、候補、トークン、アカウント名、例外本文は出力しない。集計専用ジョブはアーティファクトを作らない。ジョブ失敗はパイプラインに反映され、静的ジョブの成果物は独立して残る。

|主な理由コード|確認内容|
|---|---|
|`CI_CONTEXT_DENIED`、`CI_SHA_MISMATCH`|保護状態、実行元、プロジェクト、ブランチと対象コミット|
|`CI_CHECKOUT_FAILED`、`CI_DIRTY_CHECKOUT`、`CI_INCOMPLETE_INDEX`|Git の検査失敗、変更・残存ファイル、部分チェックアウトや変更を検出しない設定を確認|
|`CI_CLOUD_DISABLED`、`CI_MODE_INVALID`、`CI_IDENTITY_INVALID`、`CI_API_LIMIT_INVALID`、`CI_BEDROCK_INVALID`|有効化と必須変数。実行モードに必要な設定がそろうまで通信しない|
|`CI_STATIC_FAILED`、`CI_STATIC_INCOMPLETE`|対象フォルダーと静的ジョブの診断。追加処理を停止|
|`CI_WEB_IDENTITY_FAILED`、`AWS_ACCOUNT_MISMATCH`|OIDC 信頼条件・有効期限・STS 到達性と対象アカウント|
|`AWS_FETCH_FAILED`、`AWS_PARTIAL`|API 上限・権限・到達性・取得結果を確認。不取得をリソース削除として扱わない。`both` では推論に進まない|
|`BEDROCK_NO_CANDIDATES`、`BEDROCK_INVALID_CANDIDATES`|判定対象の有無と候補形式|
|`BEDROCK_ENDPOINT_UNREACHABLE`、`BEDROCK_API_FAILED`、`BEDROCK_BUDGET`、`BEDROCK_FAILED`|VPC 内の経路、モデル権限、CountTokens 対応、単価と上限。先に完了した照合集計は保持|
|`CI_CLOUD_FAILED`|追加処理の予期しない異常。秘密を含むログの自動転記を避け、固定した入力で再現を調べる|

[オフライン試験](../tests/test_ci_cloud.py)でジョブ定義、実行拒否、セッション分離、照合と推論の集計、金額上限、障害時の静的結果保持を模擬確認した。実際の社内 Runner、OIDC 発行元、IAM、DNS、VPC エンドポイント、課金を伴うモデルの疎通は未検証。
