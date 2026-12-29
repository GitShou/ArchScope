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
async function screen(browser, serverEdits = true, result = graph, apiFixture) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 950 },
    serviceWorkers: "block",
  });
  page.setDefaultTimeout(6000);
  await page.route("**/*", (route) => intercept(route, serverEdits, result));
  if (apiFixture) await page.route(origin + home + "api/**", apiFixture);
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(origin + home);
  return page;
}
async function committed(page) {
  await page
    .getByText("編集を保存中…", { exact: true })
    .waitFor({ state: "detached" });
}
async function stableCardSelection(browser) {
  const page = await screen(browser, false);
  const canvas = page.locator("main .canvas");
  const close = button(page, "詳細を閉じる");
  await card(page, "two").waitFor();

  // Opening targets the card's diagram coordinates. Switching or closing
  // instead retains the point under the centre of the unobscured canvas.
  const camera = (target) =>
    canvas.evaluate(async (area, id) => {
      await new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve)),
      );
      const { left, top } = area.getBoundingClientRect();
      const {
        clientWidth: width,
        clientHeight: height,
        scrollLeft,
        scrollTop,
      } = area;
      const matrix = area.querySelector("svg").getScreenCTM();
      const box = id
        ? area
            .querySelector('g[data-index][aria-label="' + id + '"] > rect')
            .getBoundingClientRect()
        : null;
      const { x, y } = new DOMPoint(
        box ? box.left + box.width / 2 : left + area.clientLeft + width / 2,
        box ? box.top + box.height / 2 : top + area.clientTop + height / 2,
      ).matrixTransform(matrix.inverse());
      return { x, y, scale: matrix.a, width, height, scrollLeft, scrollTop };
    }, target);
  function sameView(before, after, action) {
    const dx = Math.abs(after.x - before.x) * after.scale;
    const dy = Math.abs(after.y - before.y) * after.scale;
    const resize =
      Math.abs(after.scale / before.scale - 1) *
      Math.max(before.width, before.height);
    assert.ok(
      Math.max(dx, dy, resize) <= 1,
      action + " " + JSON.stringify({ before, after, dx, dy, resize }),
    );
  }
  async function select(id) {
    // Playwright locator.click can scroll a partially clipped card before
    // dispatching the click. Only click the visible centre of the card.
    const box = await card(page, id).locator("rect").first().boundingBox();
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await close.waitFor();
    assert.equal(await card(page, id).getAttribute("aria-pressed"), "true");
    return camera();
  }
  async function dismiss(before) {
    await close.click();
    await close.waitFor({ state: "detached" });
    sameView(before, await camera(), "close details");
  }
  await button(page, "全体表示").click();
  const fit = await camera("one");
  const opened = await select("one");
  assert.ok(opened.width < fit.width);
  sameView(fit, opened, "open at fit");
  sameView(opened, await select("two"), "switch card");
  await dismiss(opened);

  const zoom = button(page, "拡大");
  await zoom.click();
  await zoom.click();
  await canvas.evaluate((area) => area.scrollBy(54, 32));
  const scrolled = await camera("two");
  assert.ok(
    scrolled.scale > fit.scale &&
      scrolled.scrollLeft > 0 &&
      scrolled.scrollTop > 0,
  );
  const selected = await select("two");
  sameView(scrolled, selected, "open after zoom and scroll");
  const box = await canvas.boundingBox();
  const x = box.x + selected.width / 2,
    y = box.y + selected.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down({ button: "middle" });
  await page.mouse.move(x + 84, y + 42, { steps: 4 });
  await page.mouse.up({ button: "middle" });
  const panned = await camera();
  assert.ok((selected.x - panned.x) * selected.scale > 80);
  await zoom.click();
  const adjusted = await camera();
  assert.ok(adjusted.scale > selected.scale);
  await dismiss(adjusted);

  await page.setViewportSize({ width: 390, height: 844 });
  await button(page, "全体表示").click();
  await canvas.scrollIntoViewIfNeeded();
  const small = await camera("one");
  const stacked = await select("one");
  sameView(small, stacked, "open on narrow screen");
  await dismiss(stacked);

  // A stacked detail panel and a side panel use different fitting widths.
  // Crossing the breakpoint must not accumulate an extra zoom each time.
  await page.setViewportSize({ width: 925, height: 950 });
  await button(page, "全体表示").click();
  const initialScale = (await camera()).scale;
  for (let i = 0; i < 3; i++) {
    await card(page, "two").click();
    await close.waitFor();
    await page.setViewportSize({ width: 900, height: 950 });
    await dismiss(await camera());
    await page.setViewportSize({ width: 925, height: 950 });
    assert.ok(Math.abs((await camera()).scale / initialScale - 1) < 0.001);
  }
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Card details: centre on opening only, keep scale and retain the view on switch and close",
  );
}

async function analysisNotices(browser) {
  const partialRuns = runs.map((run) => ({ ...run, partial: 1 }));
  const result = {
    ...graph,
    metadata: { partial: true },
    ai_usage: {
      provider: "mock",
      model: "notice-test",
      mode: "local",
      api_attempts: 1,
    },
  };
  const job = {
    job: "first",
    status: "completed",
    run: 2,
    analysed: 4,
    reused: 0,
  };
  let starts = 0,
    polls = 0;
  const finish = Promise.withResolvers();
  const page = await screen(browser, false, result, async (route) => {
    const request = route.request();
    const api = new URL(request.url()).pathname.slice(home.length);
    if (api === "api/runs")
      return route.fulfill({
        json: { view_key, repo: "demo", runs: partialRuns },
      });
    if (api === "api/jobs")
      return route.fulfill({
        json: request.method() === "POST" ? { job: "retry-" + ++starts } : job,
      });
    if (api === "api/jobs/retry-1") {
      const running = {
        job: "retry-1",
        status: "running",
        stage: "解析中のテスト",
        analysed: 0,
        reused: 0,
      };
      if (!polls++) return route.fulfill({ json: running });
      await finish.promise;
      return route.fulfill({
        json: { ...running, status: "failed", message: "テスト用の失敗" },
      });
    }
    if (api === "api/jobs/retry-2") {
      partialRuns.unshift({ ...partialRuns[0], id: 3 });
      return route.fulfill({ json: { ...job, job: "retry-2", run: 3 } });
    }
    if (api === "api/runs/3") return route.fulfill({ json: result });
    return route.fallback();
  });
  const dark = button(page, "ダークモード");
  if ((await dark.getAttribute("aria-pressed")) !== "true") await dark.click();
  await page.locator("body.night").waitFor();
  const notices = page.getByRole("region", { name: "通知", exact: true });
  await notices.waitFor();
  assert.equal(await page.locator("nav + .analysis-notices").count(), 1);
  const completed = button(notices, "解析完了の通知を閉じる");
  const partial = button(notices, "部分解析の通知を閉じる");
  const usage = button(notices, "AI利用状況の通知を閉じる");
  const history = page.getByLabel("解析履歴", { exact: true });
  await partial.waitFor();
  await completed.click();
  await page
    .locator('[data-status="completed"]')
    .waitFor({ state: "detached" });
  await partial.click();
  await page.getByText(/部分解析です/).waitFor({ state: "detached" });
  await usage.click();
  await button(page, "リソース一覧").click();
  await button(page, "構成図").click();
  await card(page, "one").waitFor();
  assert.equal(await completed.count(), 0);
  assert.equal(await partial.count(), 0);
  assert.equal(await usage.count(), 0);
  await history.selectOption("1");
  await partial.waitFor();
  await usage.waitFor();
  assert.equal(await completed.count(), 0);
  await usage.click();
  await partial.click();

  const start = page.getByRole("button", { name: /解析を実行/ });
  await start.click();
  try {
    await button(page, "中断").waitFor();
    assert.equal(await completed.count(), 0);
    assert.equal(
      await page
        .locator('[data-status="running"] button[aria-label*="閉じる"]')
        .count(),
      0,
    );
  } finally {
    finish.resolve();
  }
  await page.locator('[data-status="failed"]').waitFor();
  assert.equal(await completed.count(), 0);
  assert.equal(
    await page
      .locator('[data-status="failed"] button[aria-label*="閉じる"]')
      .count(),
    0,
  );
  await start.click();
  await completed.waitFor();
  await partial.waitFor();
  await usage.waitFor();
  assert.equal(await history.inputValue(), "3");
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Analysis notices: independent dismissal, dark mode, run change and retry passed",
  );
}

async function noticeWarnings(browser) {
  const result = {
    ...graph,
    metadata: { partial: true },
    diagnostics: [
      { code: "AWS_TARGET_FAILED", scope: "test-only" },
      { code: "OPENAI_SKIPPED", scope: "mock-warning" },
    ],
    ai_usage: { provider: "mock", model: "mock", api_attempts: 1 },
  };
  const page = await screen(browser, false, result, async (route) => {
    const api = new URL(route.request().url()).pathname.slice(home.length);
    if (api === "api/runs")
      return route.fulfill({
        json: {
          view_key,
          repo: "demo",
          runs,
          active_aws: {
            account: "000000000000",
            region: "ap-northeast-1",
            profile: "mock",
            limit: 1,
            cache_minutes: 0,
          },
        },
      });
    if (api === "api/jobs")
      return route.fulfill({
        json: {
          job: "cancelled",
          status: "cancelled",
          analysed: 1,
          reused: 0,
          resumable: true,
          run: 1,
        },
      });
    return route.fallback();
  });
  const notices = page.getByRole("region", { name: "通知", exact: true });
  await button(notices, "部分解析の通知を閉じる").waitFor();
  await page.setViewportSize({ width: 320, height: 640 });
  await button(notices, "部分解析の通知を閉じる").click();
  assert.equal(await notices.getByRole("alert").count(), 2);
  assert.equal(await notices.locator(".notice-close").count(), 0);
  await button(notices, "再開").waitFor();
  await button(notices, "結果を表示").waitFor();
  const aws = page.getByRole("region", { name: "通常の解析の AWS 照合先" });
  await button(aws, "今回だけローカル解析").waitFor();
  assert.ok((await aws.boundingBox()).height < 320);
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Analysis notices: warnings, resume controls and compact AWS options retained",
  );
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

// ELK can temporarily unmount every card during a layout change. Wait for
// both removed and retained cards before measuring routes and positions.
async function waitForCards(scope, count) {
  const cards = scope.locator(".canvas g[data-index]");
  await cards.nth(count).waitFor({ state: "detached" });
  if (count) await cards.nth(count - 1).waitFor();
  assert.equal(await cards.count(), count);
}

function diagramArea(scope) {
  return scope
    .locator(".canvas svg")
    .evaluate(({ viewBox }) => viewBox.baseVal.width * viewBox.baseVal.height);
}

// Measure the rendered card, not its diagram-space transform. A locator
// click on the card itself can scroll it into view and mask a camera bug.
function connectionCamera(dialog, id) {
  return card(dialog, id).evaluate(async (node) => {
    await new Promise((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(resolve)),
    );
    const area = node.closest(".canvas");
    const frame = area.getBoundingClientRect();
    const rect = node.querySelector("rect").getBoundingClientRect();
    const modal = node.closest("dialog");
    const top = modal.getBoundingClientRect().top + modal.clientTop;
    const cx = frame.left + area.clientLeft + area.clientWidth / 2;
    const cy = frame.top + area.clientTop + area.clientHeight / 2;
    return {
      inView: rect.top >= top && rect.bottom <= top + modal.clientHeight,
      dx: rect.left + rect.width / 2 - cx,
      dy: rect.top + rect.height / 2 - cy,
      width: rect.width,
      height: rect.height,
      viewportWidth: area.clientWidth,
      viewportHeight: area.clientHeight,
      zoom: node.ownerSVGElement.getBoundingClientRect().width / frame.width,
    };
  });
}

async function checkCentered(dialog, id, previous) {
  const view = await connectionCamera(dialog, id);
  const details = id + " " + JSON.stringify(view);
  assert.ok(Math.abs(view.dx) <= 1 && Math.abs(view.dy) <= 1, details);
  assert.ok(
    view.width <= view.viewportWidth && view.height <= view.viewportHeight,
    details,
  );
  assert.ok(view.inView, details);
  if (previous) {
    assert.ok(Math.abs(view.zoom - previous.zoom) < 0.001, details);
    assert.ok(Math.abs(view.width - previous.width) < 1, details);
  }
  return view;
}

async function checkFocus(dialog, id) {
  const view = await checkCentered(dialog, id);
  // A short landscape canvas also needs space for the zoom controls.
  const readable = view.viewportHeight < 200 ? 120 : 200;
  assert.ok(
    view.zoom > 1 && view.width >= readable,
    id + " " + JSON.stringify(view),
  );
  return view;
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
  if (size === 250) await checkFocus(dialog, "one");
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
  await hideConnectionCards(dialog, "one");
  await waitForCards(dialog, size);
  assert.equal(await arrows(dialog), 0);
  assert.equal(await dialog.locator(".canvas g[data-count]").count(), 0);
  await button(dialog, "すべて再表示").click();
  await waitForCards(dialog, size + 1);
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

function chainGraph(size) {
  const chain = Array.from({ length: size }, (_, i) => ({
    ...nodes.one,
    id: "card-" + i,
    logical_id: "card-" + i,
    repository: i ? "other" : "main",
  }));
  return {
    ...graph,
    nodes: Object.fromEntries(chain.map((n) => [n.id, n])),
    edges: chain.slice(1).map((n, i) => ({
      source_id: chain[i].id,
      target_id: n.id,
      kind: "DEPENDENCY",
      status: "active",
    })),
  };
}

async function changeConnectionRoot(browser) {
  const page = await screen(browser, false, chainGraph(7));
  await page.getByLabel("リポジトリ", { exact: true }).selectOption("main");
  const original = card(page, "card-0");
  await original.click();
  const open = button(page, "このリソースと接続先に絞る");
  const dialog = page.locator('dialog[aria-label="接続リソース"]');
  const list = dialog.getByRole("region", { name: "接続リソース一覧" });
  const range = list.getByLabel("接続の表示範囲", { exact: true });
  const change = button(list, "このリソースを起点にする");
  const search = list.getByLabel("接続リソース一覧を検索");
  const rows = list.locator(".connection-items button[aria-pressed]");
  const row = (i) => rows.filter({ hasText: "card-" + i });
  const select = (i) => card(dialog, "card-" + i);
  async function checkRoot(root, limit, visible) {
    await waitForCards(dialog, visible.length);
    await checkFocus(dialog, "card-" + root);
    assert.equal(await range.inputValue(), String(limit));
    assert.equal(await search.inputValue(), "");
    assert.equal(await change.isDisabled(), true);
    assert.equal(await rows.count(), visible.length);
    assert.equal(await row(root).getAttribute("aria-pressed"), "true");
    assert.deepEqual(
      Object.keys(await cardPositions(dialog)).sort(),
      visible.map((i) => "card-" + i),
    );
    for (const i of visible) {
      const hops = Math.abs(i - root);
      assert.equal(
        await row(i).locator("span").innerText(),
        hops === 0 ? "起点" : hops === 1 ? "直接" : "間接・" + hops + "段先",
      );
    }
  }
  await open.click();
  await checkRoot(0, 2, [0, 1, 2]);
  await list.getByText("表示範囲", { exact: true }).waitFor();
  await range.selectOption("3");
  await select(3).waitFor();
  await select(1).click();
  await hideConnectionCards(dialog, "card-1");
  await waitForCards(dialog, 3);
  assert.ok(await change.isDisabled());

  // Selecting a card alone leaves the origin, distances and scope untouched.
  await select(2).click();
  assert.ok(await change.isEnabled());
  await select(3).click({ modifiers: ["Control"] });
  assert.ok(await change.isDisabled());
  await select(2).click();
  assert.equal(await row(0).locator("span").innerText(), "起点");
  assert.equal(await row(2).locator("span").innerText(), "間接・2段先");
  assert.equal(await select(4).count(), 0);
  await search.fill("card-2");
  assert.equal(await rows.count(), 1);
  await change.click();
  await checkRoot(2, 3, [0, 2, 3, 4, 5]);

  // On a phone both controls stay within the list. Moving from the list
  // must also preserve an out-of-range hide when the user comes back.
  await page.setViewportSize({ width: 390, height: 844 });
  for (const control of [range, change]) {
    const box = await control.boundingBox();
    assert.ok(box && box.x >= 0 && box.x + box.width <= 390);
  }
  await search.fill("card-5");
  await row(5).click();
  assert.ok(await change.isEnabled());
  assert.equal(await row(5).locator("span").innerText(), "間接・3段先");
  await change.click();
  await checkRoot(5, 3, [2, 3, 4, 5, 6]);
  await row(2).click();
  await change.click();
  await checkRoot(2, 3, [0, 2, 3, 4, 5]);

  // The list controls can scroll the entire diagram above a short dialog.
  // Both actions should bring the origin back without scrolling the page.
  await page.setViewportSize({ width: 560, height: 370 });
  const bottom = () => dialog.evaluate((el) => el.scrollTo(0, el.scrollHeight));
  await row(4).click();
  await bottom();
  assert.equal((await connectionCamera(dialog, "card-2")).inView, false);
  const backgroundY = await page.evaluate(() => window.scrollY);
  await change.click();
  await checkRoot(4, 3, [2, 3, 4, 5, 6]);
  await bottom();
  assert.equal((await connectionCamera(dialog, "card-4")).inView, false);
  await range.selectOption("1");
  await checkRoot(4, 1, [3, 4, 5]);
  await bottom();
  const offscreen = await connectionCamera(dialog, "card-4");
  assert.equal(offscreen.inView, false);
  await row(5).click();
  await checkCentered(dialog, "card-5", offscreen);
  assert.equal(await row(4).locator("span").innerText(), "起点");
  assert.equal(await page.evaluate(() => window.scrollY), backgroundY);

  await button(dialog, "元の図に戻る").click();
  await dialog.waitFor({ state: "detached" });
  assert.equal(await original.getAttribute("aria-pressed"), "true");
  await open.click();
  await checkRoot(0, 2, [0, 1, 2]);
  assert.equal(await button(dialog, "すべて再表示").count(), 0);
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Connected resources: change origin from diagram and list, distances, visibility and reopening passed",
  );
}

async function stackLabels(browser) {
  const root = "R1__cfn0123456789ab";
  const unnamed = "R1__cfnba9876543210";
  const front = root + "/Frontend";
  const back = root + "/Backend";
  const child = { file: "nested/store.yaml", fields: {} };
  const cfn = {
    [root]: {
      file: "infra/app.yaml",
      stack_name: "example-prod",
      fields: {},
      children: { [front]: child, [back]: child },
    },
    [unnamed]: { file: "infra/batch.yaml", fields: {} },
  };
  function resource(stack_id, logical_id) {
    const id = stack_id + "#" + logical_id;
    const source = { template: (cfn[stack_id] ?? child).file, line: 1 };
    return [id, { ...nodes.one, id, logical_id, stack_id, source }];
  }
  const page = await screen(browser, false, {
    ...graph,
    cfn,
    nodes: Object.fromEntries([
      resource(root, "Site"),
      resource(unnamed, "Jobs"),
      resource(front, "UiData"),
      resource(back, "ApiData"),
    ]),
  });
  const picker = page.getByLabel("スタックを絞り込み");
  const labels = await picker.evaluate((select) =>
    Object.fromEntries(
      Array.from(select.options, (option) => [option.value, option.text]),
    ),
  );
  assert.match(labels[root], /example-prod/);
  assert.match(labels[unnamed], /infra\/batch\.yaml/);
  // The same nested template is used twice. Its path alone is ambiguous.
  for (const [id, path] of [
    [front, "Frontend"],
    [back, "Backend"],
  ]) {
    assert.ok(labels[id].startsWith(path), labels[id]);
    assert.match(labels[id], /store\.yaml/);
    assert.doesNotMatch(labels[id], /cfn[a-f0-9]{12}/);
  }
  await picker.selectOption({ label: labels[front] });
  assert.equal(await picker.inputValue(), front);
  await card(page, "UiData").waitFor();
  await waitForCards(page, 1);
  await card(page, "UiData").click();
  const details = page.getByRole("complementary").filter({ hasText: "UiData" });
  assert.match(await details.innerText(), /Frontend/);
  assert.doesNotMatch(await details.innerText(), /cfn[a-f0-9]{12}/);
  await button(page, "リソース一覧").click();
  for (const [name, label] of [
    ["Site", "example-prod"],
    ["Jobs", "infra/batch.yaml"],
    ["UiData", "Frontend"],
    ["ApiData", "Backend"],
  ]) {
    const row = await page
      .getByRole("row")
      .filter({ hasText: name })
      .innerText();
    assert.ok(row.includes(label), row);
    assert.doesNotMatch(row, /cfn[a-f0-9]{12}/);
  }
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "CloudFormation: named, unnamed and repeated nested stack labels and filtering passed",
  );
}

async function stackRepositorySwitch(browser) {
  // Each repository has a single root stack and no nested templates.
  const first = "R1__cfn0123456789ab";
  const second = "R2__cfnba9876543210";
  const template = { file: "example.yml", fields: {} };
  function resource(stack_id, repository, logical_id) {
    const id = stack_id + "#" + logical_id;
    return [id, { ...nodes.one, id, stack_id, repository, logical_id }];
  }
  const page = await screen(browser, false, {
    ...graph,
    cfn: { [first]: template, [second]: template },
    nodes: Object.fromEntries([
      resource(first, "main", "Site"),
      resource(second, "other", "Jobs"),
    ]),
  });
  const repo = page.getByLabel("リポジトリ", { exact: true });
  const picker = page.getByLabel("スタックを絞り込み");
  assert.equal(await repo.inputValue(), "");
  await picker.selectOption(first);
  await waitForCards(page, 1);
  await card(page, "Site").waitFor();
  await repo.selectOption("other");
  await card(page, "Jobs").waitFor();
  await waitForCards(page, 1);
  await repo.selectOption("");
  assert.equal(await picker.inputValue(), "");
  await waitForCards(page, 2);
  assert.deepEqual(errors, []);
  await page.close();
  console.log("CloudFormation: switching repositories clears the stack filter");
}

async function longConnectionRow(browser) {
  const fixture = chainGraph(3);
  const name = "W".repeat(85);
  fixture.nodes["card-2"].logical_id = name;
  const page = await screen(browser, false, fixture);
  await card(page, "card-0").click();
  await button(page, "このリソースと接続先に絞る").click();
  const dialog = page.locator('dialog[aria-label="接続リソース"]');
  await page.setViewportSize({ width: 880, height: 415 });
  await button(dialog, "全体表示").click();
  await card(dialog, name).click();

  // Scroll manually to the first line of a tall row to inspect the icon.
  const row = dialog
    .locator(".connection-items button[aria-pressed=true]")
    .filter({ hasText: name });
  const bounds = await row.evaluate((item) => {
    const list = item.closest(".connection-items");
    const top = list.getBoundingClientRect().top + list.clientTop;
    list.scrollTop += item.getBoundingClientRect().top - top;
    const box = item.getBoundingClientRect();
    const icon = item.querySelector(".resource-symbol").getBoundingClientRect();
    return {
      height: list.clientHeight,
      rowHeight: box.height,
      offset: box.top - top,
      iconTop: icon.top - top,
      iconBottom: icon.bottom - top,
    };
  });
  assert.ok(bounds.rowHeight > bounds.height);
  assert.ok(Math.abs(bounds.offset) <= 1, JSON.stringify(bounds));
  assert.ok(
    bounds.iconTop >= 0 && bounds.iconBottom <= bounds.height,
    JSON.stringify(bounds),
  );
  await page.close();
  console.log(
    "Connected resources: a tall row keeps its icon beside the first line",
  );
}

async function checkConnectionRows(dialog, rows, search, manual) {
  const items = dialog.locator(".connection-items");
  const top = () => items.evaluate((el) => el.scrollTop);
  const middle = rows.filter({ hasText: "card-125" });
  const target = card(dialog, "card-125");
  const extra = card(dialog, "card-100");
  assert.equal(await rows.locator(".resource-symbol").count(), 251);
  assert.ok(await middle.locator(".resource-symbol").isVisible());
  assert.equal(await middle.locator("span").innerText(), "間接・125段先");

  // Selecting a diagram card marks its row, but leaves both views in place.
  await items.evaluate((el) => el.scrollTo(0, 360));
  const position = await top();
  assert.ok(position > 0);
  async function checkView(query) {
    assert.deepEqual(await connectionCamera(dialog, "card-0"), manual);
    assert.equal(await search.inputValue(), query);
    assert.equal(await top(), position);
  }
  await target.click();
  await checkView("");
  assert.equal(await middle.getAttribute("aria-pressed"), "true");
  await extra.click({ modifiers: ["Control"] });
  await checkView("");
  assert.equal(await middle.getAttribute("aria-pressed"), "true");
  assert.equal(await extra.getAttribute("aria-pressed"), "true");

  // Both searches have enough results to retain the manual scroll offset.
  await search.fill("card-1");
  await items.evaluate((el) => el.scrollTo(0, 360));
  await target.press("Enter");
  await checkView("card-1");
  assert.equal(await extra.getAttribute("aria-pressed"), "false");
  await search.fill("card-2");
  await items.evaluate((el) => el.scrollTo(0, 360));
  await extra.click();
  await checkView("card-2");
  assert.equal(await extra.getAttribute("aria-pressed"), "true");
  assert.equal(await items.locator("button[aria-pressed=true]").count(), 0);
}

async function largeComponent(browser) {
  const fixture = chainGraph(251);
  const page = await screen(browser, false, fixture);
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
    await checkFocus(dialog, "card-0");
    assert.deepEqual(
      Object.keys(await cardPositions(dialog)).sort(),
      Object.keys(fixture.nodes).slice(0, hops + 1),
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
  await checkFocus(dialog, "card-0");

  // Direct diagram selection and search leave the manual view untouched.
  await button(dialog, "全体表示").click();
  const fit = await connectionCamera(dialog, "card-0");
  assert.ok(Math.abs(fit.zoom - 1) < 0.001);
  await button(dialog, "拡大").click();
  const manual = await connectionCamera(dialog, "card-0");
  assert.ok(manual.zoom > fit.zoom);
  const search = dialog.getByLabel("接続リソース一覧を検索");
  await checkConnectionRows(dialog, rows, search, manual);
  await search.fill("card-250");
  assert.equal(await rows.count(), 1);
  assert.deepEqual(await connectionCamera(dialog, "card-0"), manual);

  // Even a distant row can be brought to the center at the current zoom.
  const last = dialog.getByRole("button", { name: /間接・250段先.*card-250/ });
  await last.click();
  assert.equal(
    await card(dialog, "card-250").getAttribute("aria-pressed"),
    "true",
  );
  const centered = await checkCentered(dialog, "card-250", manual);
  await search.fill("");
  assert.deepEqual(await connectionCamera(dialog, "card-250"), centered);
  assert.equal(
    await rows.filter({ hasText: "card-0" }).locator("span").innerText(),
    "起点",
  );
  assert.equal(await range.inputValue(), "all");

  // Repeating the same row after resetting the view should center it again.
  await button(dialog, "全体表示").click();
  assert.deepEqual(await connectionCamera(dialog, "card-0"), fit);
  await last.click();
  await checkCentered(dialog, "card-250", fit);

  // Only an added row should move the view. Deselect after a manual reset
  // so that centering either member of the previous pair would be detected.
  const middle = dialog.getByRole("button", {
    name: /間接・125段先.*card-125/,
  });
  await middle.click({ modifiers: ["Control"] });
  await checkCentered(dialog, "card-125", fit);
  assert.equal(await middle.getAttribute("aria-pressed"), "true");
  assert.equal(await last.getAttribute("aria-pressed"), "true");
  await button(dialog, "全体表示").click();
  await middle.click({ modifiers: ["Control"] });
  assert.equal(await middle.getAttribute("aria-pressed"), "false");
  assert.equal(await last.getAttribute("aria-pressed"), "true");
  assert.deepEqual(await connectionCamera(dialog, "card-0"), fit);

  // Changing from "all" to the maximum distance has identical nodes and
  // edges, but must refocus the origin rather than the selection.
  await range.selectOption("250");
  await checkFocus(dialog, "card-0");
  assert.equal(
    await card(dialog, "card-250").getAttribute("aria-pressed"),
    "true",
  );
  await range.selectOption("all");

  // Rerooting the same large component also keeps its card count unchanged.
  const change = button(dialog, "このリソースを起点にする");
  await change.click();
  await checkFocus(dialog, "card-250");
  await rows.filter({ hasText: "card-0" }).click();
  await change.click();
  await checkFocus(dialog, "card-0");

  // Fill the hole left by the hidden middle card, keeping the entire tail.
  const positions = await cardPositions(dialog);
  await middle.click();
  await hideConnectionCards(dialog, "card-125");
  await card(dialog, "card-125").waitFor({ state: "detached" });
  await waitForCards(dialog, 250);
  const remaining = await cardPositions(dialog);
  assert.deepEqual(
    Object.keys(remaining).sort(),
    Object.keys(positions)
      .filter((id) => id !== "card-125")
      .sort(),
  );
  assert.notEqual(remaining["card-126"], positions["card-126"]);
  assert.equal(await dialog.locator(".canvas g[data-edge]").count(), 248);
  await last.waitFor();
  // Narrowing the range past a hidden card must not clear its visibility rule.
  await range.selectOption("3");
  await checkRange(3);
  await range.selectOption("all");
  await card(dialog, "card-250").waitFor();
  // Below the grid threshold the long chain needs more than the usual
  // 16x ceiling. One zoom-out step must not snap it back to that ceiling.
  const focused = await checkFocus(dialog, "card-0");
  await button(dialog, "縮小").click();
  const smaller = await connectionCamera(dialog, "card-0");
  assert.ok(Math.abs(smaller.width * 1.3 - focused.width) < 1);
  await button(dialog, "拡大").click();
  await checkFocus(dialog, "card-0");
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

async function openConnectionNames(dialog, typeCount) {
  await dialog.locator(".resource-picker > button").click();
  const choices = dialog.getByRole("group", { name: "非表示にするリソース" });
  await choices.waitFor();
  const modes = choices.locator(".choice-mode button");
  // An existing hide condition adds a count, not a different default tab.
  assert.deepEqual(
    (await modes.allTextContents()).map((text) =>
      text.replace(/ \(\d+\)$/, ""),
    ),
    ["リソース種別", "リソース名", "サービス"],
  );
  assert.equal(await modes.first().getAttribute("aria-pressed"), "true");
  if (typeCount !== undefined)
    assert.equal(await choices.getByRole("checkbox").count(), typeCount);
  await choices.getByRole("button", { name: /^リソース名/ }).click();
  return choices;
}

async function hideConnectionCards(dialog, ...ids) {
  const selected = dialog.locator('.canvas g[aria-pressed="true"]');
  assert.deepEqual(
    (
      await selected.evaluateAll((items) =>
        items.map((item) => item.getAttribute("aria-label")),
      )
    ).sort(),
    [...ids].sort(),
  );
  assert.equal(
    await dialog.getByRole("button", { name: /一時的に隠す/ }).count(),
    0,
  );
  const choices = await openConnectionNames(dialog);
  for (const id of ids) {
    // A name search also reaches cards beyond the first 100 candidates.
    await choices.getByLabel("候補を検索").fill(id);
    await choices.getByRole("checkbox").check();
  }
  await dialog.page().keyboard.press("Escape");
  await choices.waitFor({ state: "detached" });
}

async function connectionVisibility(dialog, rows) {
  const positions = await cardPositions(dialog);
  const fullArea = await diagramArea(dialog);
  const edges = dialog.locator(".canvas g[data-edge]");
  const restore = button(dialog, "すべて再表示");
  assert.equal(await restore.count(), 0);

  // The hidden bridge neither changes the component nor shortens the route.
  await card(dialog, "two").click();
  await hideConnectionCards(dialog, "two");
  await card(dialog, "two").waitFor({ state: "detached" });
  await waitForCards(dialog, 2);
  assert.deepEqual(Object.keys(await cardPositions(dialog)).sort(), [
    "four",
    "one",
  ]);
  assert.ok(
    (await diagramArea(dialog)) < fullArea,
    "Removing the bridge should reclaim canvas space",
  );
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
  await hideConnectionCards(dialog, "one", "four");
  await waitForCards(dialog, 1);
  assert.deepEqual(Object.keys(await cardPositions(dialog)), ["two"]);
  assert.ok((await diagramArea(dialog)) < fullArea);
  assert.equal(await rows.count(), 1);
  await restore.click();
  await card(dialog, "four").waitFor();

  assert.deepEqual(await cardPositions(dialog), positions);
  const choices = await openConnectionNames(dialog, 2);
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
  await openConnectionNames(dialog, 2);
  await query.fill("four");
  assert.deepEqual(await cardPositions(dialog), positions);
  await button(choices, "全選択").click();
  await card(dialog, "four").waitFor({ state: "detached" });
  await waitForCards(dialog, 2);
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
  await card(page, "one").click({ modifiers: ["Control"] });
  await button(page, "選択中の2件を一時的に隠す").waitFor();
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
  await hideConnectionCards(dialog, "four");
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
  await hideConnectionCards(dialog, "one");
  await card(dialog, "one").waitFor({ state: "detached" });
  await waitForCards(dialog, 2);
  // A hidden origin has no target to centre. Fall back to fit even if
  // switching ranges leaves the same two visible cards in the diagram.
  const range = dialog.getByLabel("接続の表示範囲");
  await button(dialog, "拡大").click();
  await range.selectOption("all");
  assert.ok(Math.abs((await connectionCamera(dialog, "two")).zoom - 1) < 0.001);
  await button(dialog, "すべて再表示").click();
  await waitForCards(dialog, 3);
  assert.ok(Math.abs((await connectionCamera(dialog, "one")).zoom - 1) < 0.001);
  await hideConnectionCards(dialog, "one");
  await waitForCards(dialog, 2);
  for (const [width, height] of [
    [320, 640],
    [390, 844],
    [740, 360],
  ]) {
    await page.setViewportSize({ width, height });
    const box = await dialog.locator(".canvas").boundingBox();
    assert.ok(box && box.height >= 180 && box.width > 200);
    await openConnectionNames(dialog, 2);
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
module.exports = { button, card, errors, graph, runs, screen, view_key };

async function main() {
  const browser = await chromium.launch({
    channel: process.env.UI_BROWSER || "msedge",
    headless: true,
    args: ["--disable-background-networking", "--disable-component-update"],
  });
  try {
    await run(browser);
    await browserEdits(browser);
    await connectedResources(browser);
    await changeConnectionRoot(browser);
    await stackLabels(browser);
    await stackRepositorySwitch(browser);
    await longConnectionRow(browser);
    await largeComponent(browser);
    await incomingArrows(browser, 4);
    await incomingArrows(browser, 250);
    await pendingReview(browser);
    await analysisNotices(browser);
    await noticeWarnings(browser);
    await stableCardSelection(browser);
  } finally {
    await browser.close();
  }
}

if (require.main === module)
  main().catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
