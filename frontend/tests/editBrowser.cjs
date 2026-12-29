// Optional Playwright regression. Build the viewer in memory and intercept
// every URL, including the opening document. No local server is required.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const { buildSync } = require("esbuild");
const { outputFiles } = buildSync({
  absWorkingDir: path.resolve(__dirname, ".."),
  entryPoints: ["src/main.tsx"],
  bundle: true,
  minify: true,
  write: false,
  outfile: "app.js",
});
const assets = Object.fromEntries(
  outputFiles.map((file) => [
    "/" + path.basename(file.path),
    Buffer.from(file.contents),
  ]),
);
const origin = "http://127.0.0.1:8765";
const home = "/p/demo/";
const nodes = Object.fromEntries(
  ["one", "two", "three", "four"].map((id, i) => [
    id,
    {
      id,
      logical_id: id,
      repository: i < 3 ? "main" : "other",
      type: "AWS::S3::Bucket",
      source: { template: "example.yml", line: i + 1 },
    },
  ]),
);
const graph = { nodes, diagnostics: [], code_operations: [], edges: [] };
const view_key = "demo-history";
const runs = [2, 1].map((id) => ({
  id,
  count: 4,
  stamp: "2026-01-02",
  partial: 0,
}));
const stored = new Map(),
  writes = [],
  errors = [];
const waiting = Promise.withResolvers(),
  allow = Promise.withResolvers();
let held;
async function intercept(route, server_edits, result) {
  const request = route.request();
  const { origin: host, pathname, searchParams } = new URL(request.url());
  if (host !== origin) {
    errors.push("external request");
    return route.abort();
  }
  if (pathname === home)
    return route.fulfill({
      contentType: "text/html; charset=utf-8",
      body: '<!doctype html><meta charset="UTF-8"><meta name="session" content="test"><link rel="stylesheet" href="/app.css"><div id="root" data-launcher="0"></div><script src="/app.js"></script>',
    });
  if (assets[pathname])
    return route.fulfill({
      body: assets[pathname],
      contentType: pathname.endsWith(".js")
        ? "application/javascript"
        : "text/css",
    });
  const url = pathname.slice(home.length);
  if (url === "api/runs")
    return route.fulfill({
      json: { view_key, repo: "demo", server_edits, runs },
    });
  if (url === "api/jobs") return route.fulfill({ json: {} });
  if (/^api\/runs\/[12]$/.test(url)) return route.fulfill({ json: result });
  if (url === "api/edits") {
    const get = request.method() === "GET";
    const body = get
      ? Object.fromEntries(searchParams)
      : request.postDataJSON();
    const key = [body.mode, body.repository, body.instances].join("-");
    const record = stored.get(key) ?? { revision: 0, edit: null };
    if (get) {
      waiting.resolve();
      await allow.promise;
      return route.fulfill({ json: { version: 1, view_key, ...record } });
    }
    if (request.method() === "PUT") {
      if (
        body.revision !== record.revision ||
        body.view_key !== view_key ||
        body.version !== 1
      )
        return route.fulfill({ status: 409, json: { detail: "stale" } });
      writes.push(body);
      if (held) await held.promise;
      const revision = record.revision + 1;
      stored.set(key, { revision, edit: body.edit });
      return route.fulfill({ json: { revision } });
    }
  }
  if (pathname !== "/favicon.ico") errors.push(pathname);
  return route.fulfill({ status: 404 });
}
const card = (page, id) => page.locator('.canvas g[aria-label="' + id + '"]');
const button = (page, name) => page.getByRole("button", { name, exact: true });
const tools = (page) => page.locator("details.edits > summary");
async function screen(browser, serverEdits = true, result = graph) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 950 },
    serviceWorkers: "block",
  });
  page.setDefaultTimeout(6000);
  await page.route("**/*", (route) => intercept(route, serverEdits, result));
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(origin + home);
  return page;
}
async function committed(page) {
  await page
    .getByText("編集を保存中…", { exact: true })
    .waitFor({ state: "detached" });
}
async function pendingReview(browser) {
  const inference = {
    from: "one",
    to: "two",
    operation: "read",
    file: "sample.ts",
    line: 1,
  };
  const page = await screen(browser, false, {
    ...graph,
    inferred: [inference],
  });
  const reply = Promise.withResolvers();
  await page.route(/\/runs\/2\/review\/0\?/, async (route) => {
    await reply.promise;
    await route.fulfill({
      json: { ...graph, inferred: [{ ...inference, decision: "rejected" }] },
    });
  });
  await card(page, "one").click();
  await page.getByLabel("推定の判定 1").selectOption("rejected");
  await button(page, "このリソースと接続先に絞る").click();
  const dialog = page.locator('dialog[aria-label="接続リソース"]');
  try {
    await card(dialog, "two").click();
    assert.equal(
      await card(dialog, "two").getAttribute("aria-pressed"),
      "true",
    );
  } finally {
    reply.resolve();
  }
  await card(dialog, "two").waitFor({ state: "detached" });
  await card(dialog, "one").waitFor();
  assert.equal(await card(dialog, "one").getAttribute("aria-pressed"), "true");
  await button(dialog, "元の図に戻る").click();
  await dialog.waitFor({ state: "detached" });
  await card(page, "one").waitFor();
  assert.deepEqual(errors, []);
  await page.close();
  console.log("Connected resources: late rejection returns selection to root");
}

function cardPositions(dialog) {
  return dialog
    .locator(".canvas g[data-index]")
    .evaluateAll((cards) =>
      Object.fromEntries(
        cards.map((item) => [
          item.getAttribute("aria-label"),
          item.getAttribute("transform"),
        ]),
      ),
    );
}

async function incomingArrows(browser, size) {
  const writers = Array.from({ length: size }, (_, i) => ({
    ...nodes.two,
    id: "writer-" + i,
    logical_id: "writer-" + i,
    repository: "other",
  }));
  const page = await screen(browser, false, {
    ...graph,
    nodes: Object.fromEntries([nodes.one, ...writers].map((n) => [n.id, n])),
    edges: writers.map((n) => ({
      source_id: n.id,
      target_id: "one",
      kind: "TRAFFIC",
      status: "active",
    })),
  });
  if (size > 249)
    await page.getByLabel("リポジトリ", { exact: true }).selectOption("main");
  await card(page, "one").click();
  const arrows = (scope) =>
    scope.locator(".canvas g[data-edge] polyline[marker-end]").count();
  const original = size < 250 ? await arrows(page) : null;
  await button(page, "このリソースと接続先に絞る").click();
  const dialog = page.locator('dialog[aria-label="接続リソース"]');
  await card(dialog, "writer-0").waitFor();
  const count = await arrows(dialog);
  assert.equal(await dialog.locator(".canvas g[data-edge]").count(), size);
  const labels = await dialog
    .locator(".canvas g[data-count] text")
    .evaluateAll((items) =>
      items.map((item) => {
        if (getComputedStyle(item).display === "none")
          throw Error("hidden bundle count");
        return item.textContent;
      }),
    );
  assert.ok(labels.length > 0);
  assert.ok(count < size);
  assert.equal(
    count +
      labels.reduce((n, label) => n + Number(label.match(/×(\d+)/)[1]) - 1, 0),
    size,
  );
  if (original !== null) assert.equal(count, original);
  await card(dialog, "one").click();
  await button(dialog, "このカードを一時的に隠す").click();
  assert.equal(await arrows(dialog), 0);
  assert.equal(await dialog.locator(".canvas g[data-count]").count(), 0);
  await button(dialog, "すべて再表示").click();
  assert.equal(await arrows(dialog), count);
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Connected resources:",
    size,
    "incoming routes,",
    count,
    "arrows, bundle counts and restore passed",
  );
}

async function largeComponent(browser) {
  const chain = Array.from({ length: 251 }, (_, i) => ({
    ...nodes.one,
    id: "card-" + i,
    logical_id: "card-" + i,
    repository: i ? "other" : "main",
  }));
  const page = await screen(browser, false, {
    ...graph,
    nodes: Object.fromEntries(chain.map((n) => [n.id, n])),
    edges: chain.slice(1).map((n, i) => ({
      source_id: chain[i].id,
      target_id: n.id,
      kind: "DEPENDENCY",
      status: "active",
    })),
  });
  await page.getByLabel("リポジトリ", { exact: true }).selectOption("main");
  await card(page, "card-0").click();
  const open = button(page, "このリソースと接続先に絞る");
  await open.click();
  const dialog = page.locator('dialog[aria-label="接続リソース"]');
  const range = dialog.getByLabel("接続の表示範囲", { exact: true });
  const rows = dialog.locator(".connection-items button[aria-pressed]");
  async function checkRange(hops) {
    assert.equal(await range.inputValue(), String(hops));
    await card(dialog, "card-" + (hops + 1)).waitFor({ state: "detached" });
    await card(dialog, "card-" + hops).waitFor();
    assert.deepEqual(
      Object.keys(await cardPositions(dialog)).sort(),
      chain.slice(0, hops + 1).map((node) => node.id),
    );
    assert.equal(await dialog.locator(".canvas g[data-edge]").count(), hops);
    assert.equal(await rows.count(), hops + 1);
    await rows
      .filter({ hasText: hops === 1 ? "直接" : "間接・" + hops + "段先" })
      .waitFor();
  }
  await checkRange(2);
  await range.selectOption("1");
  await checkRange(1);
  await range.selectOption("3");
  await checkRange(3);
  await range.selectOption("all");
  await card(dialog, "card-250").waitFor();
  assert.equal(await dialog.locator(".canvas g[data-index]").count(), 251);
  assert.equal(await dialog.locator(".canvas g[data-edge]").count(), 250);
  assert.equal(await rows.count(), 251);
  const last = dialog.getByRole("button", { name: /間接・250段先.*card-250/ });
  await last.click();
  assert.equal(
    await card(dialog, "card-250").getAttribute("aria-pressed"),
    "true",
  );
  // Crossing back below the layout threshold must not repack the other cards.
  const positions = await cardPositions(dialog);
  await dialog.getByRole("button", { name: /間接・125段先.*card-125/ }).click();
  await button(dialog, "このカードを一時的に隠す").click();
  await card(dialog, "card-125").waitFor({ state: "detached" });
  const { "card-125": hidden, ...remaining } = positions;
  assert.ok(hidden);
  assert.deepEqual(await cardPositions(dialog), remaining);
  assert.equal(await dialog.locator(".canvas g[data-edge]").count(), 248);
  await last.waitFor();
  // Narrowing the range past a hidden card must not clear its visibility rule.
  await range.selectOption("3");
  await checkRange(3);
  await range.selectOption("all");
  await card(dialog, "card-250").waitFor();
  assert.deepEqual(await cardPositions(dialog), remaining);
  assert.equal(await rows.count(), 250);
  assert.equal(await dialog.locator(".canvas g[data-edge]").count(), 248);
  await button(dialog, "すべて再表示").click();
  await card(dialog, "card-125").waitFor();
  assert.deepEqual(await cardPositions(dialog), positions);
  assert.equal(await dialog.locator(".canvas g[data-edge]").count(), 250);
  await button(dialog, "元の図に戻る").click();
  await dialog.waitFor({ state: "detached" });
  await open.click();
  await checkRange(2);
  await button(dialog, "元の図に戻る").click();
  await dialog.waitFor({ state: "detached" });
  assert.equal(await page.locator(".canvas g[data-index]").count(), 1);
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Connected resources: 2-hop default, 1/3/all ranges and 251 cards without aggregation passed",
  );
}

async function connectionVisibility(dialog, rows) {
  const positions = await cardPositions(dialog);
  const edges = dialog.locator(".canvas g[data-edge]");
  const restore = button(dialog, "すべて再表示");
  assert.equal(await restore.count(), 0);

  // The hidden bridge neither changes the component nor shortens the route.
  await card(dialog, "two").click();
  await button(dialog, "このカードを一時的に隠す").click();
  await card(dialog, "two").waitFor({ state: "detached" });
  assert.deepEqual(await cardPositions(dialog), {
    one: positions.one,
    four: positions.four,
  });
  assert.equal(await edges.count(), 0);
  assert.equal(await rows.count(), 2);
  assert.equal(await rows.filter({ hasText: "two" }).count(), 0);
  assert.match(
    await rows.filter({ hasText: "four" }).innerText(),
    /間接・2段先/,
  );
  await button(dialog, "two の非表示を解除").click();
  await card(dialog, "two").waitFor();
  assert.deepEqual(await cardPositions(dialog), positions);
  assert.equal(await edges.count(), 2);

  await card(dialog, "one").click();
  await card(dialog, "four").click({ modifiers: ["Control"] });
  await button(dialog, "選択中の2件を一時的に隠す").click();
  assert.deepEqual(await cardPositions(dialog), { two: positions.two });
  assert.equal(await rows.count(), 1);
  await restore.click();
  await card(dialog, "four").waitFor();

  await button(dialog, "非表示").click();
  const choices = dialog.getByRole("group", { name: "非表示にするリソース" });
  const query = choices.getByLabel("候補を検索");
  assert.equal(await choices.getByRole("checkbox").count(), 3);
  // Clicking the label in a native modal must toggle its checkbox without
  // closing the picker while focus moves through the dialog itself.
  const bridgeLabel = choices.locator("label").filter({ hasText: "two" });
  await bridgeLabel.locator(".resource-name").click();
  await card(dialog, "two").waitFor({ state: "detached" });
  await bridgeLabel.locator(".resource-name").click();
  await card(dialog, "two").waitFor();
  await button(choices, "全選択").click();
  await dialog.getByText(/この図のカードはすべて非表示/).waitFor();
  await dialog.page().keyboard.press("Escape");
  await choices.waitFor({ state: "detached" });
  await restore.click();
  await card(dialog, "two").waitFor();
  await button(dialog, "非表示").click();
  await query.fill("four");
  assert.deepEqual(await cardPositions(dialog), positions);
  await button(choices, "全選択").click();
  await card(dialog, "four").waitFor({ state: "detached" });
  assert.equal(await rows.count(), 2);
  assert.equal(await edges.count(), 1);
  await button(choices, "全解除").click();
  await card(dialog, "four").waitFor();

  // Combine type and service conditions to hide every card, including the root.
  await button(choices, "リソース種別").click();
  await choices.getByRole("checkbox", { name: /AWS::SQS::Queue/ }).check();
  await card(dialog, "two").waitFor({ state: "detached" });
  assert.equal(await rows.count(), 2);
  await button(choices, "サービス").click();
  const s3 = choices.getByRole("checkbox", { name: /S3/ });
  await s3.check();
  await dialog.getByText(/この図のカードはすべて非表示/).waitFor();
  assert.equal(await rows.count(), 0);
  assert.deepEqual(await cardPositions(dialog), {});
  await s3.press("Escape");
  await choices.waitFor({ state: "detached" });
  await restore.click();
  await card(dialog, "two").waitFor();
  assert.deepEqual(await cardPositions(dialog), positions);
  assert.equal(await edges.count(), 2);
  assert.equal(await rows.count(), 3);
}

async function connectedResources(browser) {
  // one -> two <- four. The bridge is hidden, four is outside the chosen
  // repository, and three is visible in the original diagram but unrelated.
  const page = await screen(browser, false, {
    ...graph,
    nodes: { ...nodes, two: { ...nodes.two, type: "AWS::SQS::Queue" } },
    edges: ["one", "four"].map((source_id) => ({
      source_id,
      target_id: "two",
      kind: "DEPENDENCY",
      status: "active",
    })),
  });
  const repo = page.getByLabel("リポジトリ", { exact: true });
  const dependencies = page.getByLabel("作成依存を表示", { exact: true });
  await repo.selectOption("main");
  await dependencies.uncheck();
  await card(page, "four").waitFor({ state: "detached" });
  await card(page, "two").click();
  await button(page, "このカードを一時的に隠す").click();
  await card(page, "two").waitFor({ state: "detached" });
  const root = card(page, "one");
  await root.click();
  const before = await root.getAttribute("transform");
  const open = button(page, "このリソースと接続先に絞る");
  const dialog = page.locator('dialog[aria-label="接続リソース"]');
  const rows = dialog.locator(".connection-items button[aria-pressed]");
  await open.click();
  await dialog.locator(".canvas").waitFor();
  for (const [id, role] of [
    ["one", "起点"],
    ["two", "直接"],
    ["four", "間接・2段先"],
  ]) {
    await card(dialog, id).waitFor();
    const row = rows.filter({ hasText: id });
    assert.ok((await row.innerText()).includes(role));
    assert.equal(await row.getAttribute("aria-pressed"), String(id === "one"));
  }
  assert.equal(await rows.count(), 3);
  assert.equal(await card(dialog, "three").count(), 0);
  assert.equal(await dialog.locator(".canvas g[data-edge]").count(), 2);
  await connectionVisibility(dialog, rows);
  await dialog.getByLabel("接続リソース一覧を検索").fill("other");
  assert.equal(await rows.count(), 1);
  assert.equal(await dialog.locator(".canvas g[aria-pressed]").count(), 3);
  const indirect = rows.filter({ hasText: "four" });
  await indirect.click();
  assert.equal(await indirect.getAttribute("aria-pressed"), "true");
  assert.equal(await card(dialog, "four").getAttribute("aria-pressed"), "true");
  // Leave an independent condition active when closing each way.
  await button(dialog, "このカードを一時的に隠す").click();
  await card(dialog, "four").waitFor({ state: "detached" });
  await button(dialog, "元の図に戻る").click();
  async function checkRestored() {
    await dialog.waitFor({ state: "detached" });
    await button(page, "two の非表示を解除").waitFor();
    assert.equal(await button(page, "four の非表示を解除").count(), 0);
    assert.equal(await repo.inputValue(), "main");
    assert.equal(await dependencies.isChecked(), false);
    assert.equal(await root.getAttribute("transform"), before);
    assert.equal(await root.getAttribute("aria-pressed"), "true");
    await card(page, "three").waitFor();
    assert.equal(await card(page, "two").count(), 0);
    assert.equal(await card(page, "four").count(), 0);
  }
  await checkRestored();
  await open.click();
  await card(dialog, "four").waitFor();
  assert.equal(await rows.count(), 3);
  assert.equal(await button(dialog, "すべて再表示").count(), 0);
  await card(dialog, "one").click();
  await button(dialog, "このカードを一時的に隠す").click();
  await card(dialog, "one").waitFor({ state: "detached" });
  for (const [width, height] of [
    [320, 640],
    [390, 844],
    [740, 360],
  ]) {
    await page.setViewportSize({ width, height });
    const box = await dialog.locator(".canvas").boundingBox();
    assert.ok(box && box.height >= 180 && box.width > 200);
    await dialog.locator(".resource-picker > button").click();
    const picker = dialog.locator(".choice-items");
    assert.ok((await picker.boundingBox()).height >= 70);
    await picker.locator("label").filter({ hasText: "four" }).click();
    await card(dialog, "four").waitFor({ state: "detached" });
    await picker.locator("label").filter({ hasText: "four" }).click();
    await card(dialog, "four").waitFor();
    await page.keyboard.press("Escape");
    await picker.waitFor({ state: "detached" });
  }
  await page.setViewportSize({ width: 1440, height: 950 });
  await page.keyboard.press("Escape");
  await checkRestored();
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Connected resources: traversal, independent visibility and restoration passed",
  );
}
async function browserEdits(browser) {
  const page = await screen(browser, false);
  const kind = page.getByLabel("構成図の種類");
  const one = card(page, "one");
  const two = card(page, "two");
  const key = (mode) =>
    JSON.stringify(["archscope-layout-v1", view_key, mode, ""]);
  const saved = JSON.stringify({
    hidden: ["two"],
    pins: {},
    muted: [],
    added: [],
  });
  await one.click();
  await tools(page).click();
  // Simulate another window saving a different edit after we opened our copy.
  await page.evaluate(
    ([key, value]) => localStorage.setItem(key, value),
    [key(0), saved],
  );
  await button(page, "選択を非表示").click();
  await button(page, "未保存の編集を保存").waitFor();
  await one.waitFor({ state: "detached" });
  assert.equal(
    await page.evaluate((key) => localStorage.getItem(key), key(0)),
    saved,
  );
  await kind.selectOption("1");
  await page.getByText(/別の図に未保存の変更があります/).waitFor();
  await one.waitFor();
  await kind.selectOption("0");
  await button(page, "未保存の編集を保存").waitFor();
  await two.waitFor();
  await one.waitFor({ state: "detached" });
  page.once("dialog", (dialog) => dialog.accept());
  await button(page, "編集を再読み込み").click();
  await one.waitFor();
  await two.waitFor({ state: "detached" });
  await page.evaluate((key) => localStorage.setItem(key, "{"), key(1));
  await kind.selectOption("1");
  await page.getByText(/編集前の図を読み取り専用で表示しています/).waitFor();
  await two.waitFor();
  assert.equal(await tools(page).count(), 0);
  await page.evaluate((key) => localStorage.removeItem(key), key(1));
  await button(page, "編集を再読み込み").click();
  await tools(page).click();
  await page.getByText("編集内容の移行", { exact: true }).click();
  await page.getByLabel("編集を読み込む").setInputFiles({
    name: "broken.json",
    mimeType: "application/json",
    buffer: Buffer.from("{"),
  });
  const fileError = page.getByText(/編集ファイルの形式またはサイズ/);
  await fileError.waitFor();
  await kind.selectOption("0");
  await two.waitFor({ state: "detached" });
  await tools(page).click();
  await page.getByText("編集内容の移行", { exact: true }).click();
  assert.equal(await fileError.count(), 0);
  assert.deepEqual(errors, []);
  console.log(
    "Browser edits: conflicts, draft recovery and read-only fallback passed",
  );
}
async function run(browser) {
  const page = await screen(browser);
  await waiting.promise;
  assert.equal(await tools(page).count(), 0);
  assert.equal(await page.locator(".download").count(), 0);
  assert.equal(writes.length, 0);
  allow.resolve();
  const a = card(page, "one"),
    b = card(page, "two");
  await a.waitFor();
  const other = await screen(browser);
  await card(other, "two").waitFor();
  await a.click();
  await b.click({ modifiers: ["Control"] });
  const selection = page.locator('.canvas g[aria-pressed="true"]');
  assert.equal(await selection.count(), 2);
  await b.click({ modifiers: ["Shift"] });
  assert.equal(await selection.count(), 1);
  await b.click({ modifiers: ["Shift"] });
  const before = await b.getAttribute("transform");
  const area = await a.boundingBox(),
    x = area.x + area.width / 2,
    y = area.y + area.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 12, y + 10, { steps: 4 });
  await page.mouse.up();
  await tools(page).click();
  await committed(page);
  assert.notEqual(await b.getAttribute("transform"), before);
  assert.deepEqual(Object.keys(writes[0].edit.pins).sort(), ["one", "two"]);
  await button(page, "元に戻す").click();
  await committed(page);
  assert.equal(await b.getAttribute("transform"), before);
  await button(page, "やり直す").click();
  await page.getByLabel("選択した項目のグループ名").fill("paired");
  await button(page, "選択をグループ化").click();
  await committed(page);
  assert.deepEqual(writes.at(-1).edit.groups[0].members, ["one", "two"]);
  await button(page, "まとめて非表示").click();
  await a.waitFor({ state: "detached" });
  await committed(page);
  assert.deepEqual(writes.at(-1).edit.hidden, ["one", "two"]);
  await button(page, "元に戻す").click();
  await a.waitFor();
  await committed(page);
  held = Promise.withResolvers();
  const started = page.waitForRequest((r) => r.method() === "PUT");
  await button(page, "やり直す").click();
  await started;
  await page.getByLabel("構成図の種類").selectOption("1");
  await a.waitFor();
  held.resolve();
  await page.getByLabel("構成図の種類").selectOption("0");
  await card(page, "four").waitFor();
  assert.equal(await a.count(), 0);
  await page.getByLabel("リポジトリ", { exact: true }).selectOption("main");
  await a.waitFor();
  assert.equal(await card(page, "four").count(), 0);
  await page.getByLabel("リポジトリ", { exact: true }).selectOption("");
  await card(page, "four").waitFor();
  await page.getByLabel("解析履歴").selectOption("1");
  await card(page, "four").waitFor();
  assert.equal(await a.count(), 0);
  await card(other, "three").click();
  await tools(other).click();
  await button(other, "選択を非表示").click();
  await button(other, "未保存の編集を保存").waitFor();
  other.once("dialog", (dialog) => dialog.accept());
  await button(other, "編集を再読み込み").click();
  await card(other, "three").waitFor();
  assert.equal(await card(other, "one").count(), 0);
  assert.ok(
    writes.every((w) => w.repository === "" && !w.instances && w.mode === 0),
  );
  const oldKey = JSON.stringify(["archscope-layout-v1", view_key, 2, ""]);
  await page.evaluate((key) => localStorage.setItem(key, "{"), oldKey);
  const count = writes.length;
  await page.getByLabel("構成図の種類").selectOption("2");
  await button(page, "ブラウザーの編集を使わずに開く").click();
  await tools(page).waitFor();
  assert.equal(writes.length, count);
  assert.equal(
    await page.evaluate((key) => localStorage.getItem(key), oldKey),
    "{",
  );
  await button(page, "リソース一覧").click();
  await page
    .locator(".resource-table tbody tr")
    .filter({ hasText: "three" })
    .click();
  await page.route(
    /\/api\/edits\?mode=0&/,
    (route) => route.fulfill({ status: 503, json: {} }),
    { times: 1 },
  );
  const locate = button(page, "構成図で確認 →");
  await locate.click();
  await page
    .getByText("移動先の保存済みの編集を読み込めません。", { exact: true })
    .waitFor();
  await locate.click();
  await card(page, "three").waitFor();
  assert.equal(await card(page, "one").count(), 0);
  assert.deepEqual(errors, []);
  console.log(
    "Project edits: load barrier, multi-select, drag, group, hide, undo/redo, scopes and conflicting tabs passed",
  );
}
(async () => {
  const browser = await chromium.launch({
    channel: process.env.UI_BROWSER || "msedge",
    headless: true,
    args: ["--disable-background-networking", "--disable-component-update"],
  });
  try {
    await run(browser);
    await browserEdits(browser);
    await connectedResources(browser);
    await largeComponent(browser);
    await incomingArrows(browser, 4);
    await incomingArrows(browser, 250);
    await pendingReview(browser);
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
