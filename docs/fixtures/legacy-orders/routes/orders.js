"use strict";

// 受注係の照会・数量訂正、帳票、後付けの倉庫端末 API を同じ台帳で扱う。
var db = require("../lib/db");
var express = require("express");
var router = express.Router();

function oneOrder(id, done) {
  db.query(
    "SELECT order_no, units, state, revision FROM orders WHERE order_no = $1",
    [id],
    function (error, result) {
      if (error) return done(error);
      done(null, result.rows[0]);
    }
  );
}

function validUnits(value) {
  return /^[1-9][0-9]{0,3}$/.test(String(value));
}

// 旧端末。帳票の伝票番号から訂正画面を開く。
function showOrder(req, res, next) {
  oneOrder(req.params.id, function (error, order) {
    if (error) return next(error);
    if (!order) return res.status(404).send("伝票なし");
    res.render("order", { order: order });
  });
}

// 旧画面からのフォーム POST。締め後の伝票は訂正できない。
function reviseOrder(req, res, next) {
  if (!validUnits(req.body.units)) return res.status(400).send("数量エラー");
  db.query(
    "UPDATE orders SET units = $1, revision = revision + 1 " +
      "WHERE order_no = $2 AND revision = $3 AND state = 'OPEN' RETURNING order_no",
    [Number(req.body.units), req.params.id, req.body.revision],
    function (error, result) {
      if (error) return next(error);
      if (!result.rowCount) return res.status(409).send("再照会してください");
      res.redirect(303, "/office/orders/" + encodeURIComponent(req.params.id));
    }
  );
}

// 受注係の帳票。締めバッチと似た抽出条件だが、ここでは状態を更新しない。
function dailySheet(req, res, next) {
  db.query(
    "SELECT state, COUNT(*) AS slips, SUM(units) AS units " +
      "FROM orders WHERE business_day = $1 GROUP BY state ORDER BY state",
    [req.query.day],
    function (error, result) {
      if (error) return next(error);
      res.render("sheet", { rows: result.rows });
    }
  );
}

// 後から追加した倉庫端末用の JSON 応答。旧画面と同じ検索関数を使う。
function warehouseStatus(req, res, next) {
  oneOrder(req.params.id, function (error, order) {
    if (error) return next(error);
    if (!order) return res.sendStatus(404);
    res.json({ state: order.state, units: order.units, revision: order.revision });
  });
}

// 倉庫側は数量訂正ではなく出荷準備完了を登録する。
function markPacked(req, res, next) {
  db.query(
    "UPDATE orders SET state = 'PACKED', revision = revision + 1 " +
      "WHERE order_no = $1 AND revision = $2 AND state = 'OPEN' RETURNING revision",
    [req.params.id, req.body.revision],
    function (error, result) {
      if (error) return next(error);
      if (!result.rowCount) return res.sendStatus(409);
      res.json({ state: "PACKED", revision: result.rows[0].revision });
    }
  );
}

router.get("/orders/:id", showOrder);
router.post("/orders/:id", reviseOrder);
router.get("/reports/daily", dailySheet);
router.get("/api/orders/:id", warehouseStatus);
router.post("/api/orders/:id", markPacked);

module.exports = router;
