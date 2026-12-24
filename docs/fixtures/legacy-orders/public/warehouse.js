"use strict";

// 倉庫端末に配布される補助スクリプトの抜粋。呼び出し元の端末画面は含まない。
function readSlip(orderNo) {
  return fetch("/bridge/orders/" + encodeURIComponent(orderNo));
}

function reportPacked(orderNo, revision) {
  return fetch("/bridge/orders/" + encodeURIComponent(orderNo), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ revision: revision })
  });
}
