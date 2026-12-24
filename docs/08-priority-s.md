# 優先度S　実装範囲と試験

## 3.1 AWS構成図

Webの構成図、通常SVG・PNGに[AWS公式アイコン](https://aws.amazon.com/architecture/icons/)を同梱する。2026年7月版の抽出元URL・SHA256・再作成処理は tools/icons.py、使用する画像は frontend/src/icons.ts に置く。再作成はリポジトリ直下で `uv run python tools/icons.py <zipファイル>` を実行する。画像取得のための実行時通信はない。サービスの共通アイコンを使う型がある。

Account、Region、VPC、AZ、Subnet を階層化する。システムと AWS の Lv.3 は AWS Cloud 枠を使い、リージョンが不明なら Region 枠を省く。S3 と DynamoDB は VPC 外、Route 53 と CloudFront は Region 外。複数サブネットの共通 VPC を特定できた場合はその中の破線枠に1回だけ配置する。明示関連付けのある IPv4 デフォルトルートが IGW 宛なら Public、NAT Gateway 宛なら Private。メインルートテーブルの継承や不明な経路は未分類。実際の外部到達性は判定しない。

Lv.3 では配置と主要経路を示し、SG、IAM、ルートテーブル、リスナー、ターゲットグループなどの個別設定は Lv.4 で確認する。システム図は外部システム、HTTP・DB 接続先、Kubernetes も含む。[画面での確認方法](04-screen-design.md#diagram-levels)を参照。

ELKの階層・直角配線、交差削減、未接続ノードの整列を使用。通信線には解決済みのプロトコルとポートを表示する。密集図ではラベル重なりの余地がある。共有範囲を制限したSVG・PNGでは枠の固有名を除外する。CLIのGraphviz HTML、draw.ioは独自の簡易表現を維持。

## 3.2 AWS一覧取得

[サービス台帳](../src/archscope/services.yaml)の53型を対象にSTSでアカウントを確認し、一覧をページ単位で収集する。IAM、CloudFront、Route 53等のグローバルな一覧は対象ごとに重複し得る。機能は型ごとに段階的に追加する。

- コンピュート・配信　EC2、Auto Scaling、Lambda、API Gateway REST/v2、ECSのクラスタ・サービスとFargate情報、ECR、EKSとノードグループ、CloudFront、Route 53ホストゾーン、ELBv2とターゲットグループ
- ネットワーク　VPC、Subnet、SG、NAT Gateway、Internet Gateway、Route Table、VPC Endpoint、Transit Gateway
- データ　S3、EBS、EFS、DynamoDB、RDSインスタンス・クラスタ・Proxy・サブネットグループ・パラメータグループ、DocumentDBクラスタ・インスタンス・サブネットグループ、ElastiCacheのレプリケーショングループ・クラスタ・Serverless・サブネットグループ。ValkeyはEngineで表示
- メッセージ・監視・認証　SQS、SNS、EventBridgeバスとルール、CloudWatchメトリクスアラーム・複合アラーム・ダッシュボード、Logsロググループ、IAMロール・ユーザー・ローカルポリシー、Cognitoユーザープール・クライアント・IDプール

一覧取得は個々のサービスの内部構成やリソース間の通信関係を網羅しない。ログ本文、ユーザー属性、認証情報は保存しない。呼び出し上限・API失敗時は該当型を不完全とする。テストは tests/test_services.py でSDKのリクエスト型、レスポンス項目、ページング、親子型、エンジン振り分けを検証。

<a id="stack-reads"></a>
### CloudFormation の解析条件を取り込むときの API

Web の「CFn 解析条件」ではデプロイ済みのスタックから解析用の値を読み取る。[操作手順と除外理由](04-screen-design.md#cfn-screen)を参照。以下は正常取得時の呼び出し内訳。

| 操作 | 画面から要求する AWS API | 回数 |
|---|---|---|
| スタック一覧を取得・続きを取得 | STS GetCallerIdentity、CloudFormation ListStacks | 1ページにつき各1回 |
| 設定を取得 | STS GetCallerIdentity、CloudFormation DescribeStacks と GetTemplateSummary | STS は操作ごとに1回、残りはスタックごとに各1回 |
| 子スタックを再帰的に取得（既定で有効） | CloudFormation ListStackResources | 上記に加え、子のないスタックも含め各スタックのページ数分 |
| 取得済み一覧の文字列検索、反映先変更による再照合、解析条件への反映、ローカル再解析 | なし | 0回 |

「AWS・AI 設定」で保存した API 呼び出し上限（既定1,000回）を操作ごとに適用する。「設定を取得」では親子全体とページ送りで上限を共有する。例として、親1件と子2件で各スタックの一覧が1ページなら、設定取得は 1 ＋ 2 × 3 ＋ 3 ＝ 10 回。スタック名を直接入力した場合、事前の ListStacks は不要。

スタック名の一覧取得に成功しても設定を読み取れない場合がある。DescribeStacks の失敗は対象スタックの警告、GetTemplateSummary の失敗は定義不足による値の除外、ListStackResources の失敗は子の列挙に関する警告として確認する。

## 3.3 自動照合

ここでの照合は、設計上のリソースと AWS の取得結果を結び付けて差分を調べる操作。解析条件の取り込みとは目的と操作が異なる。

Webで「AWS と設計を照合」を選び、プレビュー後に必要に応じてスタック名、Plan JSON、個別IDを設定する。CLIは `--stack 内部stack_id=デプロイ名` を繰り返し指定できる。内部stack_idは生成JSONのnodesで確認する。Planは `--plan-json plan.json` を指定する。Terraformは起動しない。Webでファイルを指定した場合はブラウザ内でplanned_valuesの非機密IDまたはARNだけを抽出する。

優先順位は物理ID・ARNの手入力、対応するスタックのListStackResources、同一アドレスのPlan、対応型の明示名。型とIDが一意に一致した場合に比較する。タグは取得したNameとCloudFormation論理名による候補だけに留める。管理外候補には照合漏れも含む。Planのmodule、count、for_each等でアドレスが一致しない場合や一覧にARNがない場合は個別の物理IDを指定する。差分は台帳の取得項目と静的に解決できた設定の共通部分に限る。照合できないことを削除扱いしない。

## 3.4 調査と3.5 モデル選択

WebのBedrock設定から有効化する。自動選択は要約・分類でHaiku 5.5、通常解析でSonnet 5.5、自律調査でOpus 5.5を使用する。モデルID、リージョン、選択したモデルの単価、1回の予算を設定し、プレビューのモデル名と接続先を確認する。ラウンド中のモデル変更は行わない。標準接続とVPC Endpointを共通処理で扱う。

追加指示はローカルで通信・データ・コード・監視・キュー・要約に分類し、原文を送信しない。自由文への回答生成には対応しない。調査対象はプレビューで絞れる。調査時は未確定のPython・PHP・JavaScript・TypeScript SDK操作と、単一対象のAWS照合で存在が確認された対応リソースから許可済み操作を作る。AIは次の操作IDか停止を選び、ツールが根拠と残予算を検証する。Pythonは同一ファイルのダイジェスト・行・列が一致した場合に引数構造だけを再取得。追加照会はEC2、Subnet、SG、ターゲットヘルス、RDSインスタンス、DocumentDBクラスタ、DynamoDB、CloudWatchメトリクスアラーム、EFSファイルシステム、RDSクラスタ、ELBv2ロードバランサー、ElastiCacheレプリケーショングループに限定。AWS識別子や応答本文はモデルに渡さない。

最大10ラウンド、各回Converseを1回まで。CountTokensは既定で無効にし、明示した場合だけ各回1回まで実行する。AWS追加照会はアカウント確認を含めて2回分を予約。重複・範囲外・予算不足・中断で停止する。中断は実行中の通信終了後に反映する。履歴には操作名・対象・要約値・停止理由を記録する。通信経路の確定やAWS変更は行わない。通常の補助解析のみキャッシュを使う。実AWSとBedrockの接続、料金と実モデルの応答品質は未検証。

## PHP

tree-sitter-php 0.25.2（MIT）でソースを実行せず解析する。既存のPython、JavaScript、TypeScriptに加えた4言語を当面の対象とする。PHPはリポジトリ直下の module.handler と、ファイル名を指定して匿名関数を返す module.php を扱う。AWS SDK for PHP のDynamoDB、S3、SQSについて5操作を追跡し、getenvと$_ENVをIaC参照につなぐ。同じファイル内の単純な関数呼び出しとuse別名を扱う。名前空間宣言、クラス経由のDI、動的メソッド、複雑な制御フローは対象外。合成例は examples/priority-s、試験は tests/test_php.py と tests/test_priority_s.py。


## 優先度S 3.6　AIプロバイダー

3.4・3.5のBedrock設定は会社用。個人用はCodex CLIを既定とし、OpenAI APIも利用できる。 [接続先と検証範囲](09-providers.md)を参照。

## CloudFormation の対応状況（優先度Aの追加実装）

S3形式の子URL照合、ルート入力、条件評価、スタック別表示、起動時の関係候補を追加。未評価式、リポジトリに存在しない子、任意のシェル処理、ラベル衝突の完全解消は保証外。公開版の検証範囲は[回帰試験](10-benchmarks.md)を参照。

### AWS環境を使わない検証範囲

tools/mock_inventory.py は53型各100件の合成入力と取得済み情報を照合する。取得対象外と不存在を分け、設定差分と管理外候補を確認する。権限、ページング、AWSの実応答との一致はこの試験では評価しない。PHP・JavaScript・TypeScriptのSDK追加調査は構文解析で呼び出し位置と引数構造を再確認する。

## 3.2・3.3の追加調査対象

[実装状況](11-status.md)の53型は取得処理の範囲。次表は内部の関係について取得・照合を拡張または再検証する対象を示す。既存の取得項目は回帰試験に含める。

| サービス | 追加したい情報 |
|---|---|
| EC2 | ENI、Instance Profile、EBS、接続先 |
| ALB / NLB | Listener、Rule、Target Health |
| Lambda | Event Source、Layer、接続先 |
| ECS | Task Definition、Container、Service間通信 |
| EKS | Kubernetes内部の構成 |
| RDS | Writer / Reader、Replica、Proxy接続先 |
| DocumentDB | クラスタとインスタンスの役割 |
| Valkey | Primary、Replica、Shard構成 |
| Route 53 | DNSレコードと実際の接続先 |
| CloudFront | Origin、Behavior |
| IAM | ロール経由のアクセス関係 |
| CloudWatch | 監視対象、アラーム、通知先 |
| Cognito | 認証フロー、連携サービス |

複数タグだけで確定せず、ネストしたスタックの識別子、ARN、Terraform Planのモジュールとインスタンスキーを比較する。曖昧な候補と設定差分を分け、取得範囲外のリソースを管理外と断定しない。[第7優先](03-plan.md#improvements)で複数アカウント・リージョン、ReadOnlyAccess、API制限、部分失敗を実測する。
