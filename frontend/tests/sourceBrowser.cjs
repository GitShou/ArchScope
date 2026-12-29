// Optional Edge check. The opening document and every request are local fixtures.
const assert = require("node:assert/strict");
const path = require("node:path");
const { buildSync } = require("esbuild");
const { chromium } = require("playwright");
const { graph } = require("./sourceSample.mjs");
const assets = buildSync({
  absWorkingDir: path.resolve(__dirname, ".."),
  entryPoints: ["src/main.tsx"],
  write: false,
  bundle: true,
  minify: true,
  outfile: "app.js",
}).outputFiles;
const start = "http://127.0.0.1:8765";
const errors = [];
async function intercept(route) {
  const { origin, pathname } = new URL(route.request().url());
  if (origin !== start || route.request().method() !== "GET") {
    errors.push("unexpected request");
    return route.abort();
  }
  if (pathname === "/p/demo/")
    return route.fulfill({
      contentType: "text/html; charset=utf-8",
      body: '<!doctype html><meta charset="UTF-8"><meta name="session" content="test"><link rel="stylesheet" href="/app.css"><div id="root"></div><script src="/app.js"></script>',
    });
  const asset = assets.find((f) => "/" + path.basename(f.path) === pathname);
  if (asset)
    return route.fulfill({
      body: Buffer.from(asset.contents),
      contentType: pathname.endsWith(".css")
        ? "text/css"
        : "application/javascript",
    });
  const runs = [8, 7].map((id) => ({
    id,
    stamp: "2026-01-01",
    count: Object.keys(graph.nodes).length,
    partial: 0,
  }));
  if (pathname === "/p/demo/api/runs")
    return route.fulfill({ json: { repo: "demo", view_key: "test", runs } });
  if (pathname === "/p/demo/api/jobs") return route.fulfill({ json: {} });
  if (pathname === "/p/demo/api/runs/8") return route.fulfill({ json: graph });
  if (pathname === "/p/demo/api/runs/7")
    return route.fulfill({ json: { ...graph, application: undefined } });
  if (pathname !== "/favicon.ico") errors.push(pathname);
  return route.fulfill({ status: 404 });
}

async function check(browser) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 950 },
    serviceWorkers: "block",
  });
  const button = (name) => page.getByRole("button", { name, exact: true });
  const text = (value) => page.getByText(value, { exact: false }).first();
  const label = (name) => page.getByLabel(name, { exact: true });
  page.on("pageerror", (e) => errors.push(e.message));
  page.setDefaultTimeout(6500);
  await page.route("**/*", intercept);
  await page.goto(start + "/p/demo/");
  await label("リポジトリ").selectOption("web");
  await page.locator(".canvas g[data-index]").first().click();
  await button("このカードを一時的に隠す").click();
  await button("すべて再表示").waitFor();
  await label("構成図の種類").selectOption("3");
  await button("呼び出し経路を確認（4 件）").click();
  await text("80%").waitFor();
  await page
    .getByText("前回（#1）からの接続の変化")
    .waitFor({ state: "attached" });
  assert.match(
    await label("解析履歴").locator("option:checked").textContent(),
    /^#2\s/,
  );
  assert.equal(await label("解析履歴").inputValue(), "8");
  await text("リポジトリ・言語別の内訳と理由").click();
  await text("構文エラー").click();
  await text("bad.ts").waitFor();
  await text("リポジトリ・言語別の内訳と理由").click();
  await label("仕様・接続の状態").selectOption("spec_only");
  await text("実装側の処理順を特定できませんでした").waitFor();
  await label("仕様・接続の状態").selectOption("ambiguous");
  await text("接続先の候補が複数あります").waitFor();
  assert.equal(await page.locator(".source-candidates button").count(), 2);
  await button("絞り込みを解除").click();
  await label("API・呼び出し元を検索").fill("orders.ts");
  assert.equal(await page.locator(".source-menu button").count(), 1);
  await button("シーケンス図").click();
  await page.locator(".source-sequence").waitFor();
  assert.equal(await page.locator(".source-message").count(), 9);
  assert.equal(await page.locator(".source-evidence .source-step").count(), 3);
  for (const width of [1440, 950, 390]) {
    await page.setViewportSize({ width, height: 900 });
    const checked = await page.evaluate(() => {
      const box = (s) => document.querySelector(s).getBoundingClientRect();
      const lane = box(".source-actors > div > div");
      const svg = box(".source-message svg");
      return {
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        offset: Math.abs(lane.left - svg.left),
      };
    });
    assert.ok(
      checked.overflow <= 1 && checked.offset <= 1,
      JSON.stringify({ width, ...checked }),
    );
  }
  await page.setViewportSize({ width: 1440, height: 950 });
  await button("ダークモード").click();
  await button("orders.ts:41").click();
  await text("ソース解析の参照箇所").waitFor();
  // Following orders.ts from web to api resets the scoped visibility.
  assert.equal(await label("リポジトリ").inputValue(), "");
  await button("構成図").click();
  assert.equal(await button("すべて再表示").count(), 0);
  await button("リソース一覧").click();
  await button("関連する処理フローを見る →").click();
  await text("対象　PostgreSQL").waitFor();
  await button("AI 推定で根拠を確認").click();
  await text("AI 推定　1 件").waitFor();
  await button("ソース解析").click();
  await label("解析履歴").selectOption("7");
  await text("この解析履歴にはソース解析の内訳がありません").waitFor();
  assert.deepEqual(errors, []);
  console.log(
    "Source UI: status, filters, flow, sequence, responsive layout, evidence, AI, old histories",
  );
}
(async () => {
  const browser = await chromium.launch({
    channel: process.env.UI_BROWSER || "msedge",
    headless: true,
    args: ["--disable-background-networking", "--disable-component-update"],
  });
  try {
    await check(browser);
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error, errors);
  process.exitCode = 1;
});
