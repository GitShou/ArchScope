"use strict";

// 締め処理は Web サーバーと別の Node.js プロセス。処理日は引数で受け取る。
var db = require("../lib/db");

function closeSlip(row, done) {
  db.query(
    "UPDATE orders SET state = 'CLOSED', revision = revision + 1 " +
      "WHERE order_no = $1 AND revision = $2 AND state = 'PACKED'",
    [row.order_no, row.revision],
    done
  );
}

function closeDay(day, done) {
  db.query(
    "SELECT order_no, revision FROM orders " +
      "WHERE business_day = $1 AND state = 'PACKED' ORDER BY order_no",
    [day],
    function (error, result) {
      if (error) return done(error);
      var index = 0;
      function advance(err) {
        if (err || index === result.rows.length) return done(err);
        closeSlip(result.rows[index++], advance);
      }
      advance();
    }
  );
}

closeDay(process.argv[2], function (error) {
  process.exitCode = error ? 1 : 0;
  db.end();
});
