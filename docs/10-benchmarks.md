# 優先度Aの検証記録

## 依存元と依存先の表示・接続線の集約

[経路の単体試験](../frontend/tests/bundles.test.mjs)では、同一宛先への集約、別方向からの接続、移動、異なる関係の分離、他のカードの回避、枠の境界、選択時の役割、複数の共通宛先を検査する。

合成した構成図をヘッドレス Edge（1550 × 980）で確認した。6件の Lambda から RDS への接続は「×6」の矢印1本にまとまり、RDS から S3 への別の接続も残った。RDS の選択で「依存元」「依存先」の両方が表示され、詳細欄で7件の接続を確認した。依存元と依存先のドラッグ中の追従、移動の取り消しとやり直し、検索・詳細度変更、SVG・PNG 出力、公開用 SVG の固有名除外も確認した。依存元を50件に増やした例でも、同一宛先への矢印は1本だった。公開3基盤での交差数や大規模な複合経路の性能は未測定。

選択解除の回帰試験では、合成データを使った Web 画面をヘッドレス Edge（1550 × 980）で確認した。初期表示と選択解除後に依存関係の枠やラベルはなく、6件の共通矢印は残った。依存元を1件選ぶとその枝の両端のみ、共通の宛先を選ぶと直接の接続7件が強調された。余白クリックとドラッグの区別、リポジトリ・スタック・詳細度の切替、一覧の並べ替え、絞り込み、未選択時の SVG と影響範囲の表示も確認した。

<a id="physical-cfn-checks"></a>
## b044248 時点の物理構成図と実スタック取り込み

[対象コミット](https://github.com/GitShou/ArchScope/commit/b0442480be4e58d720b43aca8cfd93f39cd3a27861eb9e7078a032ad0d6ceea9)で Python 203件、フロントエンド30件の全テストが成功。以下は今回の変更に関連する確認内容。入力は合成データ、AWS はモックを使用した。

| 対象 | 確認内容 |
|---|---|
| [物理構成図のテスト](../frontend/tests/physical.test.mjs) | AWS のみの入力で両ビューの表示対象と転送経路が一致。SG・IAM の参照から通信線を作らず、複数サブネットの ALB は1回だけ配置。設定しかない場合も設定カードを表示しない。 |
| [実スタックのテスト](../tests/test_stack_inputs.py) | 一覧のページ送り、アカウントの照合、機密項目と型の除外、上限、親子の重複排除、同じ子テンプレートの個別設定、孫の条件評価を確認。手動で再照合しても AWS 呼び出しは増えず、別の解析履歴や破棄後の取得IDは拒否された。 |

ヘッドレス Edge で次の操作も確認した。ブラウザーの確認は上記の自動テスト件数に含めていない。

- 物理構成図（1550 × 980）。ALB、EC2 2台、RDS、S3 と外部接続などを含む合成入力で、AWS は5件・4線、システムは9件・7線。外部システムの手動追加、SG の検索と検索解除、関連設定から Lv.4 への移動、SVG・PNG 出力、公開用 SVG の固有名除外を確認した。
- 実スタック取り込み（1390 × 990）。Web API を模擬し、一覧を2ページ取得して2件を選択。子を含む4行の取得結果で、自動照合への復帰とエラー1回を含む5回の再照合を実行した。設定取得は最初の1回だけで、絞り込み、手動チェック、ほかの行の展開状態を維持し、3件を解析条件に反映して再解析の入力を確認した。

実 AWS・会社環境での権限や実データとの一致、公開3基盤を使った新しい Lv.3 の交差数は未検証。下記の過去の測定値と今回の合成例は入力と表示条件が異なる。

## 7515e8a 時点の検証範囲

[実装状況](11-status.md)の根拠となる過去の試験結果。以下の件数はこの時点の記録で、解析精度を示さない。

| 項目 | 結果 |
|---|---:|
| Python | 165件成功 |
| フロントエンド | 23件成功 |
| 合計 | **188件成功** |
| Ruff | 成功 |
| mypy | 成功 |
| TypeScript | 成功 |
| ESLint | 成功 |

| 検証対象 | 主な検証内容 |
|---|---|
| AWS Retail Store | Terraform・大規模構成 |
| Terraform AWS VPC | モジュール・ネットワーク |
| Serverless Patterns 7例 | Lambda・イベント連携 |
| WordPress基盤 | CloudFormation・ネスト |
| Moodle基盤 | CloudFormation・ネスト |
| WordPress本体 | PHP・HTTP・DB |
| Moodle本体 | PHP・HTTP・DB |
| ArchScope自身 | SHA-256・複数技術混在 |

WordPress・Moodle本体のPHPは合計19,311ファイル。接続候補はそれぞれ44件・48件。基盤側の構成図の交差数と本体の解析結果は別に集計する。

| 試験 | 実測結果 |
|---|---:|
| 合成リソース数 | 10,000 |
| 静的解析時間 p95 | 約5.35秒 |
| 履歴読み込み p95 | 約1.11秒 |
| 絞り込み p95 | 約131ms |
| 集約表示への復帰 p95 | 約146ms |

合成データの集約表示を含む。10万ファイル・20アカウントの総合試験は未実施。公開リポジトリの固定版と測定条件は下記を参照。

## 公開リポジトリによる回帰試験

PowerShellでプロジェクトのルートから実行する。初回はGitHubへHTTPSで接続する。取得対象は [benchmarks.json](../src/archscope/benchmarks.json) に固定し、毎回SHA-256を照合する。ハッシュ不一致は失敗とし、取得物の再確認後に手動で更新する。対象コード、Terraform、ビルド、AWS、AIは実行しない。

```powershell
uv run --frozen archscope benchmark run --suite public
uv run --frozen archscope benchmark run --suite public --offline
uv run --frozen archscope benchmark compare --suite public
uv run --frozen archscope benchmark run --suite large --size 10000 --repeat 20
```

入力保存先は %TEMP%/archscope-public、結果は diagram-output/benchmarks/<suite>/run-*.json。--cache と --output で変更できる。--memory はPythonの割り当てピークを測る。計測負荷が変わるため通常実行とは別に比較する。compare は最新と直前、または --baseline で指定したJSONを比較する。実行条件、入力版、反復数の相違は終了値2。実行エラーはrunで1、比較での退行は3。件数と時間の変化は確認用で、単独で退行とは判定しない。

|対象と固定版|対象範囲|ノード|関係|診断|
|---|---|---:|---:|---:|
|[Retail Store](https://github.com/aws-containers/retail-store-sample-app/tree/d7a380b843e0759e58754f74188ea18252a51415/terraform)|terraform 以下の76ファイル|206|243（確定120、条件付き123）|572|
|[Terraform AWS VPC](https://github.com/terraform-aws-modules/terraform-aws-vpc/tree/de96717ffa9ef9315ea14687055c0d53f85db5c6)|ルートモジュール。examplesは除外|79|147（条件付き147）|711|
|[Serverless Patterns](https://github.com/aws-samples/serverless-patterns/tree/d6b7ed3ad50f89a72dcb2f922d395b85be749f9b)|SAMテンプレート7件|15|15（全種合計）|2|
|[WordPress](https://github.com/aws-samples/aws-refarch-wordpress/tree/ad192b9605b988643e8cb381fc7293da05d0ffad/templates)|新規VPC版、子URL照合12件|139|267|83|
|[Moodle](https://github.com/aws-samples/aws-refarch-moodle/tree/dbb43e629d207b148ab4c69dd9c42283f6549702/templates)|00-main.yaml、子URL照合10件、部分解析|103|196|81|

基盤等の公開11ケースのオフライン再実行でグラフの一致を確認。公開リポジトリ全体の品質を示す数値ではない。SAMの正解集合では論理ID 15件、確定した直接依存の重複を除いたペア10件を全件検出し、余分な検出は0件。ランタイム通信やIAM実効権限は採点外。Terraformは一部のみ採点。VPCで公開・非公開のサブネットと経路表の関連、VPC、Internet Gatewayに関する正例8件・負例4件が全件一致した。元の診断を維持し、HCL式からの補足は条件付きに限定。補足前はRetail Storeが148件、VPCが2件。VPCの147件すべての正しさは未検証。診断には複数種類があり、件数は誤検出数を意味しない。

### CloudFormationの判定条件

固定版の templates/ 以下のYAMLを無改変で展開。親は WordPress の aws-refarch-wordpress-master-newvpc.yaml と Moodle の 00-main.yaml。スタック名はそれぞれ wordpress、moodle。WordPress の AvailableAWSRegion で主要スタックが有効になる us-east-1 を共通の基準にした。実環境のリージョン設定は変更しない。

|ケース|有効|無効|未確定|起動時の条件付き関係|Lv.4 表示ノード|
|---|---:|---:|---:|---|---:|
|WordPress|99|37|3|EFS 1件|102|
|Moodle|81|18|4|SSM 9件|85|

ノード数は解析できた子を含む。URLの照合数には同じファイルの複数回利用や解析失敗も含む。Moodle の 05-codepipeline.yaml は76〜77行の DeploymentOption が重複する。該当する子の内部は採点外とし、部分解析と NESTED_DUPLICATE_KEY 1件を期待する。両ケースで NESTED_UNMAPPED が0件、VPC・ALB・EFS・DBCluster・Auto Scaling グループが有効、起動時の候補数が表と一致することを検査する。グラフの関係数は表示用の統合前。全関係の正解率は未測定。状態を含む比較形式v2からは基準結果を取り直す。

Chromeで Lv.4 の WordPress の rds に絞ると4ノード・5線。全スタックで ap-northeast-1 に切り替えると66ノード、us-east-1 に戻すと102ノード。両ケースで無効表示とスタック枠を確認した。

## 大規模試験

Windowsで合成CloudFormation 40ファイル、1万リソース、5千関係の静的解析を20回実行。95パーセンタイルは5,345.61 ms。全回のグラフハッシュが一致し、診断は0件。AWS・AIの呼び出しなし。AI追加効果、20アカウントと10万ファイルを含むN01全条件は未評価。

### Web描画と履歴

Node.jsからPlaywrightを利用できる環境で、ビルド済み画面、Chrome、uv run --frozen python tools/history_benchmark.py を使用する。一時SQLiteとループバック専用のサーバーに30リポジトリ分の識別子、1万ノード、5万関係からなる2つの合成履歴を保存し、ブラウザーから交互に開く。実AWSへの接続なし。Windows 10.0.26320、Core i7-8700K、32 GB、Chrome 159.0.8154.113、1440×900、集約後2〜3ノード。初回表示2,124 msは単発。初回以外は20回、グラフ描画と2フレーム経過までのp95は履歴選択1,106 ms、1件に絞り込み131 ms、集約復帰146 ms。別試験の模擬APIでは初回5,779 ms、再読み込み501 ms。どちらも実プロジェクトの性能保証ではない。

## 実装の境界と次の検証

- A0、A8　公開回帰と合成解析を実装。部分正解集合と描画指標を追加。AI有無の比較は後述の限定した例のみ。全体の正解率は未評価。
- A1　Webで最大30件のローカルディレクトリまたは公開GitHubを登録できる。Gitはブランチ名と任意の完全なコミットID（SHA-1は40桁、SHA-256は64桁）を入力し、保存時にbare cloneまたはfetchして選択版を展開する。作業ツリーは変更しない。非公開Git、ブランチ一覧取得、削除は未対応。
- A2　プロセス内でプロジェクトごとに1ジョブを実行し直近20件を保持。停止は処理境界で反映する。ローカル再開時はリポジトリ単位で結果を再利用する。HCLの補足参照と接続候補はファイルのハッシュで再利用する。IaCの基礎解析は変更リポジトリ全体で再実行。プロセス再起動後の再開は未対応。外部処理は再プレビューする。
- A3　条件付き依存を識別して表示し、参照の状態を計測。添字、スプラット、関数・条件式内の参照、locals、ローカルモジュール引数と出力に対応。count・for_each の件数推定とPlanの添字別照合に対応。静的グラフの個別インスタンスへの展開は未対応。
- A4　Pythonの同一ディレクトリの静的import、別名、関数呼び出しを最大8段・64組まで追跡。Pythonの単一継承とラッパー、JS/TSの名前付き相対import、PHPの単一静的include/requireを追加。HTTPとDBのリテラル、JSON/YAMLの特定キー、SQL操作を候補化。ホストをハッシュ化し、名前空間付きService DNSの一致先が一つならリポジトリ横断で候補を作る。動的な接続文字列、複数クラスタ識別、汎用のクラス解決は未対応。
- A5　GitHub Actionsのjobsとneeds、DockerfileのFROMと名前付きステージのCOPY --fromを抽出。コマンド本文を保存しない。Ansibleのplayとroles、Shell/PowerShellの特定コマンド、Kubernetes Serviceとラベル、Helm Chart依存を抽出。Helmテンプレート展開や任意スクリプトの実行経路は対象外。
- A6　11種類の表示を切り替える。サービスタイプと既知の関係による抽出で、IAMは関連リソース、外部接続は入口候補、差分はAWS照合結果、影響範囲は選択ノードの上流・下流。実効権限や到達性の判定は未対応。
- A7　ドラッグ固定、接続追加、接続とノードの非表示、再表示、Undo/Redoを実装。保存先は同じブラウザーのlocalStorage。手動グループの作成・折りたたみ・展開・解除、外部ノードの追加・削除、テーマ切替を追加。手動グループは表示中の自動枠に優先する。

## 詳細度別の描画確認

**旧表示の記録**　以下の表示件数と交差数はシステムの Lv.3 に設定カードや作成依存を含めていた時点のもの。現在の Lv.3 ではこれらを省く。

Chrome 1440×850、システム図、作成依存あり。無効なCloudFormationリソースを除いた表示。各欄はカード数 / 線数。公開例の入力は上記の固定版。

|対象|Lv.1 概要|Lv.2 論理|Lv.3 物理|Lv.4 全リソース|
|---|---:|---:|---:|---:|
|WordPress|10 / 7|22 / 19|73 / 105|102 / 158|
|Moodle|7 / 3|16 / 12|55 / 77|85 / 129|
|Retail Store|9 / 2|24 / 19|70 / 73|206 / 243|

3例で概要の内訳から個別表示への移動を確認。概要は主要サービスを抽出し、非表示ノードを経由する通信を補完しない。表示の減少は精度向上を示す指標ではない。Python 148件とフロントエンド14件が成功。公開11ケースで回帰なし。この時点の計測は基盤のみ。本体の追加検証は下記を参照。

### 配置と線の評価

ローカルWebに対象3例の履歴がある状態で、ChromeとPlaywrightが使える環境から `node tools/levels-benchmark.cjs 8770 8771 8772` を実行。新規解析やAWS取得は行わない。直交する異なる線分の内部交点を数え、端点と同一直線の重なりを除く。カードとラベルの衝突はブラウザーでの外接矩形から計測する。

|対象|概要の交差|論理の交差|物理の交差|全リソースの交差|
|---|---:|---:|---:|---:|
|WordPress|5|10|133|138|
|Moodle|1|13|64|71|
|Retail Store|0|0|42|773|

機能層の初期順と行入れ替え後を比較。概要・論理で交差合計43→29。全12表示でカード同士の重なり0、線ラベル同士の重なり7→2、カードに重なった線ラベル27→14。概要・論理では後者2指標も0。全リソースでは特にRetail Storeの交差が多く残る。

WordPress・MoodleのテンプレートとRetail StoreのTerraformを個人用の送信前解析で確認。3件とも現行のPython SDK推定候補は0件。外部送信を行わず、当時の実推論は[合成例と模擬RDSの検証](09-providers.md)に限定した。

## WordPress・Moodle本体の追加検証

形式v3の公開13ケースをオフラインで反復し、全ケースの比較で変更・退行は0件。従来のMoodle基盤は重複キーによる部分解析のまま。本体は固定ZIPからPHPを読み、上限は20,000ファイル、合計192 MiB、各2 MiB。設定例とテストを含む。

|本体|PHPファイル|関係を検出したファイル|ノード|HTTP|DB|SQL|
|---|---:|---:|---:|---:|---:|---:|
|[WordPress 6.8.3](https://github.com/WordPress/WordPress/tree/ba9e7f97f08a7fbb88fbfa35641bcc230500b37a)|1,650|43|87|41|2|1|
|[Moodle 5.0.3](https://github.com/moodle/moodle/tree/1b2d270397613a3889a24f59be0ee6d0292a7556)|17,661|47|95|11|4|33|

関係はファイル・種別・ラベル単位に集約した条件付きの候補。実行回数やユニークなホスト数は計測していない。WordPressでは wp-config-sample.php 32行、wp-includes/update.php 213行、wp-includes/class-wpdb.php 1988行を照合。Moodleでは config-dist.php 43行、lib/dml/mysqli_native_moodle_database.php 573行、lib/filelib.php 3829行を照合し、同ファイル1641行のコメントを除外した。

[READMEの手順](../README.md)で検出ファイルのみをWebへ渡す。Chromeで概要は双方4ノード3線。詳細の表示領域はWordPressが718×5818から2420×1565、Moodleが828×6338から2420×1705へ変化した。tools/levels-benchmark.cjs 8773 8774 で全8表示の交差、カード同士、線ラベル同士、線ラベルとカードの重なりがすべて0。WordPressの編集移行で外部追加後の88ノードを復元し、取り消しで87に戻った。

個人用Codex実行1回で、上記設定例を除く本体4ファイルからDynamicHTTP・DynamicDB各2件、合成したGetObject・SendMessage・PutItem・TerraformReference各1件が候補として返った。既存5関係をレビューし、SDKの3件を推定に分離。静的な8辺に変化なし。入力9,220、出力222トークン。モデルの精度や実通信の証明には使わない。

模擬AWSでは取得4,823件に対し一致4,370、設定差分400、管理外候補53。定義側5,300件の残り530件は取得完了時に未検出、取得不完全時に不明となった。Python 157件、フロントエンド17件が成功。

### 配布の確認

Windowsの新規Python 3.12.14仮想環境で固定依存とwheelをインストールし、uv pip check で31パッケージの整合性を確認した。開発ツリー外でCLIとWebのヘルプ表示、PHPの動的HTTP検出を確認。依存を初めて取得する際はネットワーク接続を要する。

### Git形式の実リポジトリ検証

Web APIから一時プロジェクトを作り、公開URLのブランチ先頭、桁数の不一致（HTTP 422）、完全なIDの大文字指定、解析ジョブ、結果の metadata.revisions の順に確認した。Git URLから解析対象のファイルを抽出し、ルート設定なしで解析したため、個別テンプレートのベンチマークとは範囲が異なる。

|対象|形式・ブランチ|ノード|関係|診断|
|---|---|---:|---:|---:|
|[ArchScope](https://github.com/GitShou/ArchScope/commit/f8ed16a0ec79000b7b08c1d61fb0fd3a8201c5413a9d74715d0948915fad57df)|SHA-256・main|64|62|13|
|[aws-refarch-wordpress](https://github.com/aws-samples/aws-refarch-wordpress/commit/ad192b9605b988643e8cb381fc7293da05d0ffad)|SHA-1・master|358|671|310|

ArchScopeはChromeでプロジェクト登録から構成図表示、編集画面での64桁ID照合まで確認。13件は未対応リソース、Terraformの式やインスタンス、サブネット関連の静的解析診断。Gitの取得・版の照合は成功した。Windowsの長い保存先パスにはArchScopeから呼ぶGitのみに core.longpaths=true を指定する。

### 構成図のズーム回帰試験

frontend/tests/zoom.test.mjs でホイールのデルタ単位と、スクロール後や全体表示より縮小した場合の座標変換を確認する。ブラウザーではカーソル下のSVG座標をズーム前後の getScreenCTM() で比較する。拡縮ボタンを連続操作し、スクロール後やスクロールバーの表示切り替え時にもキャンバスの中心座標がずれないことを確認する。通常スクロールと「全体表示」での復元も確認する。

パン操作では等倍・拡大・縮小時のマウス移動量と図の移動量を比較し、余白の左ドラッグとリソース上の中央ドラッグを確認する。リソースの左ドラッグ、移動後のCtrl＋ホイール、全体表示の復元も検査する。

### 単一HTMLのオフライン検証

以下の件数は Lv.3 の表示変更前の記録。

WordPressの新規VPCテンプレートでLv.4、暗色、倍率1.3を指定し、Webの出力から通常版と公開版を生成。検証サーバーを停止し、Chromeをオフラインで開いてLv.1〜4で12、21、75、107件、AWSで102件、ネットワークで50件の表示を確認した。rds検索は6件。スタックの選択、各タブの移動、Lv.2でHTMLを再保存して21件の再表示、公開版107件の表示を確認。HTTPリクエスト・画面エラーともに0件。frontend/tests/standalone.test.mjs では機密値の除外、スクリプト終了文字列の無害化、各共有範囲の匿名化を検査する。
