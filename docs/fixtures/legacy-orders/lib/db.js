"use strict";

// ArchScope の静的解析専用。Web、夜間処理、直接の読み込みのすべてをここで止める。
throw new Error("読み取り専用の合成資料です。実行できません。");

var Pool = require("pg").Pool;
module.exports = new Pool({
  connectionString: process.env.ORDERS_DATABASE_URL,
  max: 5
});
