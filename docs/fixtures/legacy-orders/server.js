"use strict";

// 旧サーバーの起動処理を示す資料。最初の require で必ず停止する。
require("./lib/db");
var express = require("express");
var app = express();
var orders = require("./routes/orders");

app.set("view engine", "ejs");
app.set("views", __dirname + "/views");
app.use(express.urlencoded({ extended: false }));
app.use(express.json());
app.use("/static", express.static(__dirname + "/public"));
app.use("/", orders);
app.listen(process.env.PORT || 3100, "127.0.0.1");
