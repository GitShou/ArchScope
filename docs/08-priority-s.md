# 優先度S　実装範囲と試験

以下は `551a7d7` 時点の機能と検証範囲。見出しの番号は[開発計画](03-plan.md)に対応する。[再レビュー](12-review.md)の S・A・B は指摘の優先度を表す。

## 3.1 AWS構成図

Webの構成図、通常SVG・PNGに[AWS公式アイコン](https://aws.amazon.com/architecture/icons/)を同梱する。2026年7月版の抽出元URL・SHA256・再作成処理は tools/icons.py、使用する画像は frontend/src/icons.ts に置く。再作成はリポジトリ直下で `uv run python tools/icons.py <zipファイル>` を実行する。画像取得のための実行時通信はない。サービスの共通アイコンを使う型がある。

Account、Region、VPC、AZ、Subnet を階層化する。システムと AWS の Lv.3 は AWS Cloud 枠を使い、リージョンが不明なら Region 枠を省く。S3 と DynamoDB は VPC 外、Route 53 と CloudFront は Region 外。複数サブネットの共通 VPC を特定できた場合はその中の破線枠に1回だけ配置する。明示関連付けのある IPv4 デフォルトルートが IGW 宛なら Public、NAT Gateway 宛なら Private。メインルートテーブルの継承や不明な経路は未分類。実際の外部到達性は判定しない。

Lv.3 では配置と主要経路を示し、SG、IAM、ルートテーブル、リスナー、ターゲットグループなどの個別設定は Lv.4 で確認する。システム図は外部システム、HTTP・DB 接続先、Kubernetes も含む。[画面での確認方法](04-screen-design.md#diagram-levels)を参照。

ELKの階層・直角配線、交差削減、未接続ノードの整列を使用。通信線には解決済みのプロトコルとポートを表示する。密集図ではラベル重なりの余地がある。共有範囲を制限したSVG・PNGでは枠の固有名を除外する。CLIのGraphviz HTML、draw.ioは独自の簡易表現を維持。

## 3.2 AWS一覧取得

[サービス台帳](../src/archscope/services.yaml)の65型を対象にSTSでアカウントを確認し、一覧をページ単位で収集する。IAM、CloudFront、Route 53等のグローバルな一覧は対象ごとに重複し得る。機能は型ごとに段階的に追加する。

- コンピュート・配信　EC2、Auto Scaling、Lambda、API Gateway REST/v2、ECSのクラスタ・サービスとFargate情報、ECR、EKSとノードグループ、CloudFront、Route 53ホストゾーン、ELBv2とターゲットグループ
- ネットワーク　VPC、Subnet、SG、NAT Gateway、Internet Gateway、Route Table、VPC Endpoint、Transit Gateway
- データ　S3、EBS、EFS、DynamoDB、RDSインスタンス・クラスタ・Proxy・サブネットグループ・パラメータグループ、DocumentDBクラスタ・インスタンス・サブネットグループ、ElastiCacheのレプリケーショングループ・クラスタ・Serverless・サブネットグループ。ValkeyはEngineで表示
- メッセージ・監視・認証　SQS、SNS、EventBridgeバスとルール、CloudWatchメトリクスアラーム・複合アラーム・ダッシュボード、Logsロググループ、IAMロール・ユーザー・ローカルポリシー、Cognitoユーザープール・クライアント・IDプール

一覧取得の対象は各型の識別子と選択した属性に限る。ログ本文、ユーザー属性、認証情報は保存しない。サービス内の関係や実際の通信経路をすべて取得することはできない。

- Web はアカウントとリージョンの組を最大100件指定できる。1実行の構成取得 API 上限は最大1,000回で、対象ごとに残りの枠を配分する。SDK の STS 確認・ページ送り・詳細取得も枠に含める。複数対象の一部で認証や接続に失敗した場合は、その対象の失敗を記録して次に進む。
- ECS の詳細は同一クラスタで最大10件ずつ取得し、返却順に頼らず ARN で対応付ける。ページトークンの反復、取得失敗、上限到達時には該当する型の取得を不完全とする。
- Web の一覧キャッシュは既定で無効。1〜1,440分を指定すると、プロファイル、アカウント、リージョン、照合用スタック名の集合が同じで、全取得項目が完了した結果をメモリに最大32件保持する。再利用時の一覧取得は0回で、照合は今回の指定でやり直す。

[サービス台帳の試験](../tests/test_services.py)で SDK の要求形式、応答項目、親子型、エンジン振り分けを検査し、[一覧の試験](../tests/test_inventory.py)で重複ページ、属性競合、権限不足、ECS の一括取得を模擬した。

<a id="stack-reads"></a>
### CloudFormation の解析条件を取り込むときの API

Web の「CFn 解析条件」ではデプロイ済みのスタックから解析用の値を読み取る。[操作手順と除外理由](04-screen-design.md#cfn-screen)を参照。以下は正常取得時の呼び出し内訳。

| 操作 | 画面から要求する AWS API | 回数 |
|---|---|---|
| スタック一覧を取得・続きを取得 | STS GetCallerIdentity、CloudFormation ListStacks | 1ページにつき各1回 |
| 設定を取得 | STS GetCallerIdentity、CloudFormation DescribeStacks と GetTemplateSummary | STS は操作ごとに1回、残りはスタックごとに各1回 |
| 子スタックを再帰的に取得（既定で有効） | CloudFormation ListStackResources | 上記に加え、子のないスタックも含め各スタックのページ数分 |
| 取得済み一覧の文字列検索、反映先変更による再照合、解析条件への反映、ローカル再解析 | なし | 0回 |

この表は SDK の構成取得分を示す。別途、[CLI による認証](#aws-profile-check)を行う。「AWS・AI 設定」で保存した API 呼び出し上限（既定1,000回）を操作ごとに適用する。「設定を取得」では親子全体とページ送りで上限を共有する。例として、親1件と子2件で各スタックの一覧が1ページなら、設定取得は 1 ＋ 2 × 3 ＋ 3 ＝ 10 回。スタック名を直接入力した場合、事前の ListStacks は不要。

スタック名の一覧取得に成功しても設定を読み取れない場合がある。DescribeStacks の失敗は対象スタックの警告、GetTemplateSummary の失敗は定義不足による値の除外、ListStackResources の失敗やページトークンの反復は子の列挙に関する警告として確認する。親子は合計200スタックまで。取得済みの照合用データはプロジェクトごとに最大8回分をメモリに保持し、解析履歴 ID と取得 ID の組で区別する。

## 3.3 自動照合

ここでの照合は、設計上のリソースと AWS の取得結果を結び付けて差分を調べる操作。解析条件の取り込みとは目的と操作が異なる。

Web で「AWS と設計を照合」を選び、プレビュー後にスタック名、Plan JSON、個別 ID を必要に応じて設定する。全対象のノード ID とスタック ID を実行前に確認し、無効な指定が1件でもあればどの対象にも接続しない。Plan はブラウザー内で `planned_values` から秘密扱いされていない ARN または ID を抽出する。

CLI では AWS 取得時に `--stack 内部stack_id=デプロイ名` を繰り返し指定できる。内部 ID は生成 JSON の `nodes` で確認する。`--plan-json plan.json` は AWS 取得時と保存済みスナップショットの照合時に使える。対応表・Plan・スナップショットの読み込みと出力先の上書き可否を推論前に確認する。Terraform は起動しない。

照合の優先順位は手入力の物理 ID・ARN、スタック内の論理 ID、Plan のアドレス、対応型の明示名。型と識別子で一意に結び付く場合に、取得項目と静的に解決できた設定の共通部分を比較する。Name タグや CloudFormation の論理名タグは候補に留める。管理外候補には照合漏れも含む。

| 条件 | 判定 |
|---|---|
| 同じ対象・型・物理 ID が複数ページにある | 同一行をまとめる。属性の競合は照合から外し、型の取得を不完全とする |
| 同じスタックの論理 ID に異なる物理 ID が返る | 競合を記録し、その論理 ID は手動指定がなければ `unknown` とする |
| Terraform の module・count・for_each を含む Plan | モジュール階層を含め一意に決まるブロックに対応付ける。添字付き ID は個別に比較し、親全体の状態は `unknown` とする |
| 一覧に一致する実体がない | ARN 以外の物理 ID を手動指定し、対象型の取得が完了した場合だけ `not_found`。他は `unknown` とし、削除を断定しない |

## 3.4 調査と3.5 モデル選択

Web の AI 設定で自律調査を有効にする。会社用の Bedrock ではモデル ID を直接指定するか、自動選択の各欄に登録する。自動選択は要約・分類に Haiku 欄、通常解析に Sonnet 欄、自律調査に Opus 欄の ID を使う。モデルの提供状況や単価は自動取得しない。対象リージョン、単価、予算を設定し、プレビューで選択結果と接続先を確認する。第5優先で[ラウンド指定の切替](09-providers.md#investigation-policy)を追加した。未指定なら初回のモデルを維持する。

追加指示は端末内で通信・データ・コード・監視・キュー・要約に分類し、原文は送信しない。調査対象はプレビューで絞れる。AI は次の操作 ID か停止を選び、ツールが根拠と残予算を検証する。

- コードは Python・PHP・JavaScript・TypeScript の未確定な SDK 操作について、ファイル内容、行、列、操作名を再確認し、引数の構造を要約する。明示的に追加した条件付き IaC 参照や PHP の動的接続候補では、根拠ファイルの変更有無と行の範囲を確認する。
- AWS の追加照会は単一対象で照合済みの EC2、Subnet、SG、ターゲットヘルス、RDS インスタンス・クラスタ、DocumentDB クラスタ、DynamoDB、CloudWatch メトリクスアラーム、EFS ファイルシステム、ELBv2 ロードバランサー、ElastiCache レプリケーショングループに限る。AWS 識別子や応答本文はモデルに渡さない。

調査は既定5ラウンド、最大10ラウンドで各回の推論は1回まで。Bedrock の CountTokens は明示時のみ各回1回まで。AWS 追加照会にはアカウント確認を含む2回分の枠が必要になる。重複・範囲外の操作や予算不足で停止する。中断時は処理の区切りで停止し、保存した調査の操作名・対象・要約値・停止理由を[部分履歴](06-quality.md)で確認できる。調査には通常補助の推論キャッシュを使わない。通信経路の確定や AWS 変更は行わない。

## PHP

tree-sitter-php 0.25.2（MIT）でソースを実行せず解析する。既存のPython、JavaScript、TypeScriptに加えた4言語を当面の対象とする。PHPはリポジトリ直下の module.handler と、ファイル名を指定して匿名関数を返す module.php を扱う。AWS SDK for PHP のDynamoDB、S3、SQSについて5操作を追跡し、getenvと$_ENVをIaC参照につなぐ。同じファイル内の単純な関数呼び出しとuse別名を扱う。名前空間宣言、クラス経由のDI、動的メソッド、複雑な制御フローは対象外。合成例は examples/priority-s、試験は tests/test_php.py と tests/test_priority_s.py。


## 優先度S 3.6　AIプロバイダー

3.4・3.5のBedrock設定は会社用。個人用はCodex CLIを既定とし、OpenAI APIも利用できる。 [接続先と検証範囲](09-providers.md)を参照。

## CloudFormation の対応状況（優先度Aの追加実装）

自動探索では JSON・YAML の親を解析時と同じ入力で評価する。解決できた子は独立ルートから除き、同じ子ファイルを使う兄弟スタックは別々に残す。親から渡された値、別スタックの出力参照、条件が偽の子と孫を[合成例](../tests/test_discover.py)で検査した。明示したルートは自動除外しない。S3 URL は対応するローカルファイルを探し、外部取得しない。未評価の式やファイル不足は未解決になり得る。

### AWS環境を使わない検証範囲

`tools/mock_inventory.py` は65型各100件の合成入力で、取得対象外と未検出、設定差分、管理外候補を検査する。この試験と[通常の回帰試験](10-benchmarks.md)は検証範囲が異なる。再レビューでは実 AWS の権限・応答・所要時間、Bedrock の接続・料金・応答品質を測定していない。

## 3.2・3.3の追加調査対象

[実装状況](11-status.md)の65型は取得処理の範囲。次表は内部の関係について取得・照合を拡張または再検証する対象を示す。既存の取得項目は回帰試験に含める。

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

複数タグだけで確定せず、ネストしたスタックの識別子、ARN、Terraform Planのモジュールとインスタンスキーを比較する。曖昧な候補と設定差分を分け、取得範囲外のリソースを管理外と断定しない。[東京での一覧取得と模擬試験の結果](10-benchmarks.md#checks-delivery)を参照。

<a id="static-services"></a>
## 第2優先で追加した静的解析の対応台帳

[12型と Terraform の対応名](03-plan.md#aws-resource-coverage)を両形式で検証した。下表の Lv.3 に表示する型は7つ。設定を含む全12型は Lv.4 で確認できる。第13優先で全12型を AWS 取得台帳にも追加した。

| サービス | Lv.3 の主要な型 | 追加の型・確認できる関係 |
|---|---|---|
| Step Functions | StateMachine | 静的にたどれる Task の呼び出しと実行ロールを分ける。動的な宛先は診断に残す |
| OpenSearch | Domain、Collection | ドメインのサブネットや SG の参照、アプリの接続先候補。旧 Terraform の elasticsearch_domain も対応 |
| Systems Manager | Parameter、Document | Association と対象。パラメータ値やドキュメント本文は出力しない |
| WAFv2 | WebACL | WebACLAssociation、RuleGroup、IPSet。リージョン内の関連付けと CloudFront 側の指定を区別 |
| Scheduler | Schedule | ScheduleGroup、実行条件、状態、起動先、ロール、失敗時の送信先。無効時は起動先への実行線を付けない |

[合成例](../tests/test_static_services.py)と[描画確認](10-benchmarks.md#checks-p1-p4)を参照。

## 第6優先で確認した変更

- 図の編集を登録プロジェクトごとに保存する。別タブとの競合や古い登録からの更新を拒否し、複製・同名再登録で履歴や配置を共有しない。
- 構成図と一覧のフィルターは候補の全選択・全解除に対応する。サービスを除外すると、隣接表示や折りたたんだグループからも該当リソースを除く。
- AWS の主対象は作成・編集と設定画面で同期する。実環境への自動照合は[第13優先](03-plan.md#project-aws)で実装した。試験範囲は[第6優先の検証記録](10-benchmarks.md#checks-p6)を参照。

## 第7優先で確認した変更

- [ソース解析](04-screen-design.md#source-analysis)で言語別の件数、前回との接続差分、API 単位の経路を確認できる。解析に成功しても、実装に接続を特定できる記述がない場合は接続数が増えない。
- 変数の上書き、同名の API、Compose の公開ポートと待受ポートの違い、DB のアドレスとポートの違いを[合成例で検査](10-benchmarks.md#checks-p7)した。複数候補の自動確定を避け、推定は静的な根拠と別に表示する。
- 実際の通信、実行中のコンテナ、AWS 上の配置は未確認。実環境との照合は[第13優先](03-plan.md#aws-live)で扱う。

## 配布後の追加対応

0.1.4 で[画面と処理状態の照合](10-benchmarks.md#checks-state)を追加した。[中断した解析の再開](../tests/test_job_recovery.py)では、同じプロジェクト ID でも登録内容を変更した場合に旧入力で再開できないことを確認する。[ブラウザー試験](../tools/project_smoke.cjs)では共有範囲を変更した後に旧範囲の出力を保存しないことも検査する。

0.1.3 で [Windows のフォルダー選択](../src/archscope/windows_picker.py)の表示と切断時の終了を修正した。[選択と保存の試験](../tests/test_launcher.py)と[ブラウザー試験](../tools/project_smoke.cjs)では、再読み込みと再選択、Git 管理外の保存を検査する。

0.1.2 で [Windows ポータブル版](13-distribution.md)に切り替えた。展開した本体の[整合性](../tests/test_portable.py)、[保存先の分離と移動](../tests/test_portable_data.py)、[配布 ZIP での起動](../tools/verify_windows.py)を検査する。

0.1.1 で[操作ガイド](ArchScope-Guide.html)の画面内リンクと Windows 版への同梱を追加した。[配信とアクセス制限](../tests/test_guide.py)、[更新検知](../tests/test_frontend_build.py)、[ブラウザー操作](../tools/project_smoke.cjs)、[配布物の更新](../tools/verify_windows.py)を検査する。

<a id="aws-profile-check"></a>
## AWS 設定の有効性を確認する

Web・ポータブル版で実 AWS に接続する場合は、起動した PC の利用者アカウントで AWS CLI v2 と指定プロファイルを準備する。ポータブル版に CLI、プロファイル、SSO セッションは同梱しない。

| 操作 | 接続確認の範囲 |
|---|---|
| プロジェクトの「保存して開く」、インポートの確定、「AWS・AI 設定」の「設定を保存」 | アカウント ID・リージョン・プロファイルが揃った新規・変更先、自動照合を有効化した主対象。自動照合が無効でも、新しい接続先の保存時には確認する。追加先も順に確認し、失敗・中断時は設定全体の保存を止める。 |
| 「AWS 接続を確認」 | 入力中の1対象を確認する。設定の保存、構成の取得、解析は行わない。 |
| AWS 一覧の取得・実環境照合・CloudFormation のスタック取得 | 指定プロファイルで各対象を事前確認する。構成キャッシュの利用時も確認する。認証先が違う場合、その対象への構成取得は進めない。 |
| 設定画面を開く、履歴閲覧、照合先を変えずに他の設定を保存、通信なしのプレビュー、ローカル解析 | CLI の認証は行わない。ArchScope のコマンドライン実行や CI でもブラウザー認証を自動起動しない。 |

1. 指定したプロファイル・リージョンで [aws sts get-caller-identity](https://docs.aws.amazon.com/cli/latest/reference/sts/get-caller-identity.html) を実行し、返ったアカウントと照合する。接続先の候補を探したり、別プロファイルに切り替えたりしない。
2. SSO の期限切れ・キャッシュなしを示す場合だけ、同じプロファイルで [aws sso login](https://docs.aws.amazon.com/cli/latest/reference/sso/login.html) を1回実行する。ブラウザーで接続先を確認して承認すると STS を再実行する。STS は各30秒、ログインは300秒で待機を打ち切る。
3. CLI の認証は、表の構成取得 API 上限と実績の外で行う。1確認ごとに STS 1回、再認証時のみログインと STS もう1回。構成取得時には SDK でもアカウントを確認し、この SDK 呼び出しは上限に算入する。SSO 内部の通信数とは異なる。
4. 接続確認の成功はアカウントの一致まで。各サービスの読み取り権限や取得の完全性は「診断」から確認する。502 などが続く場合は、同じ PC の CLI、プロファイル、社内プロキシ・証明書、対象 API の権限を順に確認する。認証エラーは既定の説明に置き換え、CLI の生出力、認証先 ARN やトークンを診断に保存しない。
