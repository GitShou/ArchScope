# 旧受注台帳の静的解析サンプル

架空の受注係が使う伝票訂正画面に、倉庫端末の API と夜間締めを継ぎ足した設定・コードの抜粋。CommonJS、コールバック、EJS、直書きの SQL が残り、[一つのルートファイル](routes/orders.js)に画面、入力検査、日報、倉庫処理が同居する。

**このフォルダー自体をローカル解析の起点にする。** 親の fixtures から解析するとテスト用ファイルとして除外されることがある。AWS 照合・AI・外部依存の取得は不要。実行用ではなく、[DB モジュール](lib/db.js)は接続前に停止し、[cron の設定例](deploy/orders.cron)も無効化してある。

## 図で確認したい関係

| 入口 | [nginx](deploy/nginx.conf) 転送後・処理 | PostgreSQL の orders 表 |
|---|---|---|
| [旧画面](views/order.ejs)の /office/orders/:id | GET /orders/:id で照会、POST /orders/:id で数量訂正 | SELECT、OPEN の行を UPDATE |
| 受注日報 /office/reports/daily | GET /reports/daily で状態別集計 | SELECT のみ |
| [倉庫端末](public/warehouse.js)の /bridge/orders/:id | GET /api/orders/:id で照会、POST /api/orders/:id で出荷準備完了 | SELECT、OPEN から PACKED へ UPDATE |
| [夜間締め](batch/close-day.js) | 毎日 02:15 に前営業日の伝票を抽出する想定 | SELECT、PACKED から CLOSED へ UPDATE |

**誤接続を避ける点**　旧画面と倉庫端末は同じ [Web プロセス](server.js)を使い、照会関数 oneOrder を共有する。二つの POST は別処理。夜間締めは HTTP から呼ばれず、別プロセスで独立した接続プールを使う。

**不明点**　上表は入力を人が読んだ場合の期待関係。EJS のフォーム送信、cron の起動、同じテーブルへのアクセスまで自動抽出できるとは限らない。接続先は共通の環境変数 ORDERS_DATABASE_URL で指定する設計だが、その値、実際の接続先、起動実績、前営業日の決め方は含めていない。
