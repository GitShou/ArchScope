// Run with NODE_PATH containing Playwright. Default is a serverless, synthetic Edge test.
// --assets DIR selects an existing app.js/app.css build. --smoke or --measure-only
// isolate the regression suite or the 20-sample run. HISTORY_PORT uses history_benchmark.py.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { parseArgs } = require("node:util");
const { chromium } = require("playwright");
const { diagramMetrics } = require("./diagram-metrics.cjs");

const { values: flags } = parseArgs({
  options: {
    assets: { type: "string" },
    smoke: { type: "boolean" },
    "measure-only": { type: "boolean" },
  },
});
const port = process.env.HISTORY_PORT;
if (port) assert.match(port, /^\d{1,5}$/);
assert.ok(
  !port || (!flags.assets && !flags.smoke),
  "HISTORY_PORT supplies its own assets and data",
);
assert.ok(!flags.smoke || !flags["measure-only"]);
const origin = "http://127.0.0.1:" + (port || "8765");
const channel = process.env.UI_BROWSER || (port ? "chrome" : "msedge");
const viewport = { width: 1440, height: 900 };
const historyLabel = "解析履歴";

async function visibility(page) {
  await page.locator(".diagram-visibility .resource-picker > button").click();
  return page.getByRole("group", { name: "非表示にするリソース" });
}

// A new ELK pass can briefly detach the entire SVG. Wait for the complete
// replacement before checking coordinates, links or the restored zoom.
async function waitForCards(scope, count) {
  const cards = scope.locator(".canvas svg g[data-index]");
  await cards.nth(count).waitFor({ state: "detached" });
  if (count) await cards.nth(count - 1).waitFor();
  assert.equal(await cards.count(), count);
}

function assets() {
  if (flags.assets)
    return Object.fromEntries(
      ["app.js", "app.css"].map((name) => [
        name,
        fs.readFileSync(path.join(flags.assets, name)),
      ]),
    );
  // Build in memory, without modifying a previous build or starting a server.
  const root = path.resolve(__dirname, "../frontend");
  const { buildSync } = require(require.resolve("esbuild", { paths: [root] }));
  const { outputFiles } = buildSync({
    absWorkingDir: root,
    entryPoints: ["src/main.tsx"],
    bundle: true,
    minify: true,
    outfile: "app.js",
    write: false,
  });
  return Object.fromEntries(
    outputFiles.map((file) => [
      path.basename(file.path),
      Buffer.from(file.contents),
    ]),
  );
}

function fixture(small) {
  const nodes = {},
    edges = [];
  const count = small ? 5 : 10000;
  for (let i = 0; i < count; i++) {
    const id = "n" + i;
    nodes[id] = {
      id,
      logical_id: small
        ? ["flowSource", "flowMiddle", "flowTarget", "flowFar", "extra"][i]
        : "worker" + i,
      repository: "repo" + (i % 30),
      type: i % 2 ? "AWS::Lambda::Function" : "AWS::DynamoDB::Table",
      source: { template: "synthetic.tf", line: i + 1 },
    };
  }
  for (let i = 0; i < (small ? 3 : 50000); i++) {
    edges.push({
      source_id: "n" + (i % count),
      target_id: "n" + ((i + 1 + Math.floor(i / count) * 2) % count),
      status: small && i === 2 ? "conditional" : "confirmed",
      kind: "DATA_ACCESS",
    });
  }
  const model = { nodes, edges, diagnostics: [], code_operations: [] };
  const runs = { 2: JSON.stringify(model) };
  if (!small) {
    nodes.n1.type = "AWS::S3::Bucket";
    runs[1] = JSON.stringify(model);
  }
  return {
    runs,
    history: {
      repo: "synthetic",
      view_key: "fixture",
      runs: Object.keys(runs)
        .reverse()
        .map((id) => ({ id: +id, stamp: "2026-01-01", count, partial: 0 })),
    },
  };
}

async function setup(browser, files, small) {
  const page = await browser.newPage({ viewport, serviceWorkers: "block" });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.setDefaultTimeout(18000);
  const mock = port ? null : fixture(small);
  await page.route("**/*", (route) => {
    const req = route.request(),
      url = new URL(req.url());
    if (url.origin !== origin || req.method() !== "GET") {
      errors.push("Unexpected request outside fixture");
      return route.abort();
    }
    if (port) return route.continue();
    const p = url.pathname;
    if (p === "/")
      return route.fulfill({
        contentType: "text/html; charset=utf-8",
        body: '<!doctype html><meta charset="utf-8"><meta name="session" content="test"><link rel="stylesheet" href="/app.css"><div id="root" data-launcher="0"></div><script src="/app.js"></script>',
      });
    if (p === "/app.js" || p === "/app.css")
      return route.fulfill({
        body: files[p.slice(1)],
        contentType: p.endsWith(".js") ? "application/javascript" : "text/css",
      });
    if (p === "/api/runs") return route.fulfill({ json: mock.history });
    if (p === "/api/jobs") return route.fulfill({ json: {} });
    if (p.startsWith("/api/runs/") && mock.runs[p.split("/").pop()])
      return route.fulfill({
        contentType: "application/json",
        body: mock.runs[p.split("/").pop()],
      });
    if (p !== "/favicon.ico") errors.push("Unexpected fixture route: " + p);
    return route.fulfill({ status: 404 });
  });
  return { page, errors, mock };
}

// Browser-side timestamps include React layout, ELK and two animation frames,
// but not Playwright's wait for a control or initial HTTP transfer and JSON parsing.
async function clocks(page) {
  await page.addInitScript(
    (historyLabel) => {
      const timing = (window.uiTiming = {});
      const json = Response.prototype.json;
      Response.prototype.json = async function () {
        const body = await json.call(this);
        const match = new URL(this.url).pathname.match(/^\/api\/runs\/(\d+)$/);
        if (match) {
          timing.model = performance.now();
          timing.run = Number(match[1]);
        }
        return body;
      };
      document.addEventListener(
        "click",
        (e) => {
          if (e.target.matches('.diagram-visibility .choice-items input[type="checkbox"]'))
            timing.input = performance.now();
        },
        true,
      );
      document.addEventListener(
        "change",
        (e) => {
          if (e.target.getAttribute("aria-label") === historyLabel)
            timing.change = performance.now();
        },
        true,
      );
    },
    historyLabel,
  );
}

async function ready(page, run, start, filtered = false) {
  const result = await page.waitForFunction(
    ({ run, start, filtered }) => {
      const svg = document.querySelector(".canvas svg"),
        t = window.uiTiming;
      if (t.run !== run || !t[start] || !svg) return false;
      const nodes = [...svg.querySelectorAll("g[data-index]")];
      const edges = [...svg.querySelectorAll("g[data-edge]")];
      if (nodes.length !== (filtered ? 1 : run === 1 ? 3 : 2)) return false;
      if (filtered) {
        if (
          !/^Lambda.*5000\s*件/.test(nodes[0].getAttribute("aria-label")) ||
          edges.length
        )
          return false;
      } else {
        if (
          !svg.querySelector("g[data-boundary=Summary]") ||
          edges.length !== (run === 1 ? 4 : 2)
        )
          return false;
        const sum = (items, attr) =>
          items.reduce(
            (n, item) =>
              n +
              Number(
                (attr ? item.getAttribute(attr) : item.textContent).match(
                  /(\d+)\s*件/,
                )?.[1] || 0,
              ),
            0,
          );
        if (sum(nodes, "aria-label") !== 10000 || sum(edges) !== 50000)
          return false;
      }
      if (!nodes.every((n) => n.getBoundingClientRect().width > 0))
        return false;
      return new Promise((resolve) =>
        requestAnimationFrame(() =>
          requestAnimationFrame(() => {
            if (!svg.isConnected) return resolve(false);
            resolve(performance.now() - t[start]);
          }),
        ),
      );
    },
    { run, start, filtered },
  );
  const ms = await result.jsonValue();
  await result.dispose();
  return ms;
}

async function measure(browser, files) {
  const { page, errors } = await setup(browser, files, false);
  await clocks(page);
  const times = { model: [], filter: [], summary: [], page: [] };
  const geometry = {};
  for (let i = 0; i < 20; i++) {
    const start = performance.now();
    await page.goto(origin + "/");
    times.model.push(await ready(page, 2, "model"));
    if (i === 0) console.log("cold", performance.now() - start);
    if (i === 0) geometry.initial = await diagramMetrics(page);
    const picker = await visibility(page);
    await picker.getByRole("button", { name: "サービス", exact: true }).click();
    const dynamo = picker.getByRole("checkbox", { name: /DynamoDB/ });
    await dynamo.check();
    times.filter.push(await ready(page, 2, "input", true));
    await dynamo.uncheck();
    times.summary.push(await ready(page, 2, "input"));
    await page.keyboard.press("Escape");
    // history_benchmark.py, like the mock, returns the latest entry (2) first.
    await page.getByLabel(historyLabel).selectOption("1");
    times.page.push(await ready(page, 1, "change"));
    if (i === 0) geometry.history = await diagramMetrics(page);
    assert.deepEqual(errors, []);
  }
  const p95 = Object.fromEntries(
    Object.entries(times).map(([key, samples]) => [
      key,
      samples.slice().sort((a, b) => a - b)[
        Math.ceil(samples.length * 0.95) - 1
      ],
    ]),
  );
  console.log(
    JSON.stringify({
      platform: os.release(),
      cpu: os.cpus()[0].model,
      ramGB: Math.round(os.totalmem() / 2 ** 30),
      browser: browser.version(),
      channel,
      viewport,
      mode: port ? "loopback" : "mock",
      geometry,
      cache: "new document, same browser context, routing disables HTTP cache",
      input: { repositories: 30, nodes: 10000, edges: 50000 },
      operation: { filter: "hide DynamoDB summary", summary: "show DynamoDB summary" },
      display: { initial: [2, 2], filtered: [1, 0], history: [3, 4] },
      ms: times,
      p95,
      pass: {
        model: p95.model <= 3000,
        filter: p95.filter <= 500,
        page: p95.page <= 5000,
      },
    }),
  );
  await page.close();
}

async function reopen(page, level, expected, forbidden = [], restoredSource) {
  const menu = page.locator("details.download");
  if (!(await menu.evaluate((el) => el.open)))
    await menu.locator("summary").first().click();
  await page.getByLabel("出力範囲").selectOption(level);
  const [drawing] = await Promise.all([
    page.waitForEvent("download"),
    menu.getByRole("button", { name: "DRAWIO", exact: true }).click(),
  ]);
  const xml = fs.readFileSync(await drawing.path(), "utf8");
  await drawing.delete();
  for (const value of forbidden)
    assert.ok(!xml.includes(value), "Disclosure in shared draw.io");
  const shape = await page.evaluate((data) => {
    const parsed = new DOMParser().parseFromString(data, "application/xml");
    const nodes = [...parsed.querySelectorAll('mxCell[vertex="1"][id^="n"]')];
    const edges = [...parsed.querySelectorAll('mxCell[edge="1"]')];
    const ids = new Set(nodes.map(n => n.id));
    return {
      vertices:nodes.length,
      edges:edges.length,
      valid:!parsed.querySelector("parsererror") && edges.every(e => ids.has(e.getAttribute("source")) && ids.has(e.getAttribute("target"))),
    };
  }, xml);
  assert.deepEqual(shape,{vertices:expected,edges:await page.locator(".canvas svg g[data-edge]").count(),valid:true});
  const pending = page.waitForEvent("download");
  await menu.getByRole("button", { name: "HTML", exact: true }).click();
  const file = await pending;
  const html = fs.readFileSync(await file.path(), "utf8");
  const match = html.match(/id="archscope-snapshot">(.+?)<\/script>/s);
  assert.ok(match, "Missing embedded snapshot");
  for (const value of forbidden)
    assert.ok(
      !match[1].includes(value),
      "Unexpected text in " + level + " HTML: " + value,
    );
  const offline = await page
    .context()
    .browser()
    .newPage({ viewport, serviceWorkers: "block" });
  const errors = [];
  offline.on("pageerror", (e) => errors.push(e.message));
  await offline.route("**/*", (r) => {
    errors.push("offline request");
    return r.abort();
  });
  try {
    await offline.setContent(html);
    await offline.waitForFunction(
      (n) =>
        document.querySelectorAll(".canvas svg g[data-index]").length === n,
      expected,
    );
    assert.equal(
      await offline
        .locator(".canvas g[data-edge] polyline[stroke-dasharray]")
        .count(),
      1,
      "The conditional link should remain dashed after reopening",
    );
    if (level === "local") {
      const selector = '.canvas g[aria-label="flowSource"]';
      assert.equal(
        await offline.locator(selector).getAttribute("transform"),
        await page.locator(selector).getAttribute("transform"),
      );
      await offline.getByRole("button", { name: "extra の非表示を解除" }).click();
      await offline.locator('.canvas g[aria-label="extra"]').waitFor();
      await waitForCards(offline, 5);
      // The pin lies under extra in the full layout. Avoid overlap without
      // discarding the manual position in the compact layout.
      assert.equal(await offline.locator(selector).getAttribute("transform"), restoredSource);
      const picker = await visibility(offline);
      await picker.getByRole("button", { name: /^リソース名/ }).click();
      await picker.getByRole("checkbox", { name: /extra/ }).check();
      await waitForCards(offline, 4);
      assert.equal(
        await offline.locator(selector).getAttribute("transform"),
        await page.locator(selector).getAttribute("transform"),
      );
    } else {
      const snapshot = JSON.parse(match[1]);
      const root = snapshot.sharedLinks[0].a;
      const reachable = new Set([root]);
      for (const id of reachable) {
        for (const {a,b} of snapshot.sharedLinks) {
          if (a === id) reachable.add(b);
          if (b === id) reachable.add(a);
        }
      }
      const index = Object.keys(snapshot.graph.nodes).indexOf(root);
      await offline.locator('.canvas g[data-index="' + index + '"]').click();
      await offline.getByRole("button", {name:"このリソースと接続先に絞る"}).click();
      const dialog = offline.locator('dialog[aria-label="接続リソース"]');
      const scope = dialog.getByLabel("接続の表示範囲");
      assert.equal(await scope.inputValue(), "2");
      await scope.selectOption("all");
      await dialog.locator(".canvas").waitFor();
      await waitForCards(dialog, reachable.size);
      assert.equal(await dialog.getByRole("button", { name: /一時的に隠す/ }).count(), 0);
      const choices = await visibility(dialog);
      await choices.getByRole("button", { name: /^リソース名/ }).click();
      const rootChoice = choices.locator("label").filter({ has: offline.getByTitle(root, { exact: true }) });
      await rootChoice.getByRole("checkbox").check();
      await waitForCards(dialog, reachable.size - 1);
      assert.equal(await choices.getByRole("checkbox").count(), reachable.size);
      const dialogText = await dialog.innerText();
      for (const value of forbidden) assert.ok(!dialogText.includes(value), "Disclosure in shared connections");
      await offline.keyboard.press("Escape");
      await choices.waitFor({state:"detached"});
      await dialog.getByRole("button", {name:"すべて再表示"}).click();
      await waitForCards(dialog, reachable.size);
      await dialog.getByRole("button", {name:"元の図に戻る"}).click();
      await dialog.waitFor({state:"detached"});
      const depth = offline.getByLabel("構成図の詳細度");
      assert.equal(await depth.inputValue(), "4");
      for (const value of ["1","2","3","4"]) {
        await depth.selectOption(value);
        await offline.locator(".canvas svg g[data-index]").first().waitFor();
        const count = await offline.locator(".canvas svg g[data-index]").count();
        assert.ok(count <= expected);
        if (value === "4") assert.equal(count,expected);
        const text = await offline.locator("#root").innerText();
        for (const value of forbidden) assert.ok(!text.includes(value), "Disclosure in shared diagram");
      }
    }
    assert.deepEqual(errors, []);
    return JSON.parse(match[1]);
  } finally {
    await offline.close();
    await file.delete();
  }
}

async function smoke(browser, files) {
  const { page, errors, mock } = await setup(browser, files, true);
  await page.goto(origin + "/");
  const card = (name) => page.locator('.canvas g[aria-label="' + name + '"]');
  await card("extra").waitFor();
  const positions = () => page.locator(".canvas g[data-index]").evaluateAll(
    items => Object.fromEntries(items.map(item => [
      item.getAttribute("aria-label"), item.getAttribute("transform"),
    ])),
  );
  const original = await positions();
  const drawingWidth = () => page.locator(".canvas svg").evaluate(svg => svg.viewBox.baseVal.width);
  const width = await drawingWidth();
  const zoomIn = page.getByRole("button", { name: "拡大", exact: true });
  await zoomIn.click();
  const scale = () => page.locator(".canvas").evaluate(el => Number(el.style.getPropertyValue("--zoom") || 1));
  const startZoom = await scale();
  assert.ok(startZoom > 1);
  const picker = await visibility(page);
  await picker.getByRole("button", { name: "リソース名", exact: true }).click();
  const search = picker.getByLabel("候補を検索");
  await search.fill("flowMiddle");
  assert.deepEqual(await positions(), original);
  assert.equal(await scale(), startZoom);
  await picker.getByRole("checkbox", { name: /flowMiddle/ }).check();
  await waitForCards(page, 4);
  const compact = await positions();
  assert.deepEqual(
    Object.keys(compact).sort(),
    Object.keys(original).filter(name => name !== "flowMiddle").sort(),
  );
  assert.ok(await drawingWidth() < width, "The missing middle step must not leave a blank column");
  assert.notEqual(compact.flowTarget, original.flowTarget);
  assert.equal(await page.locator(".canvas g[data-edge]").count(), 1);
  assert.equal(await scale(), 1);
  await page.keyboard.press("Escape");
  await zoomIn.click();
  assert.ok(await scale() > 1);
  await visibility(page);
  await picker.getByRole("button", { name:"全選択" }).click();
  await page.getByText(/この図のカードはすべて非表示/).waitFor();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name:"すべて再表示",exact:true }).click();
  await card("extra").waitFor();
  assert.equal(await scale(), 1);
  assert.equal(await drawingWidth(), width);
  assert.deepEqual(await positions(), original);
  await visibility(page);
  await picker.getByRole("button", { name: "リソース名", exact: true }).click();
  await picker.getByRole("checkbox", { name: /extra/ }).check();
  await page.keyboard.press("Escape");
  await card("extra").waitFor({ state: "detached" });
  await card("flowMiddle").click();
  await page.getByRole("button", {name:"ミニマップ"}).click();
  const map = page.locator(".minimap");
  await page.getByRole("button", { name:"選択を中央に" }).click();
  const marker=map.locator("rect").last();
  const start=await marker.getAttribute("x");
  await map.click({position: {x: 180,y: 64}});
  assert.notEqual(await marker.getAttribute("x"),start);
  await page.getByRole("button", { name:"拡大", exact:true }).click();
  await page.getByRole("button", { name:"選択を中央に" }).click();
  const distance = await card("flowMiddle").evaluate(el=>{
    const area=el.closest(".canvas"), frame=area.getBoundingClientRect();
    const m=el.getScreenCTM(), c=new DOMPoint(100,43).matrixTransform(m);
    return Math.hypot(c.x-frame.left-area.clientWidth/2,c.y-frame.top-area.clientHeight/2);
  });
  assert.ok(distance<2, "Selected resource should be centered: " + distance);
  assert.ok(Number(await map.locator("rect").last().getAttribute("width"))>0);
  await page.getByRole("button", {name:"ミニマップ"}).click();
  await page.getByRole("button", { name:"全体表示",exact:true }).click();
  const badges = page.locator(
    ".canvas g[data-dependency-source], .canvas g[data-dependency-target]",
  );
  assert.deepEqual(
    await badges.evaluateAll((rows) =>
      rows.map((n) => n.getAttribute("aria-label")).sort(),
    ),
    ["flowMiddle", "flowSource", "flowTarget"],
  );
  assert.equal(
    await card("flowSource").getAttribute("data-dependency-source"),
    "",
  );
  assert.equal(
    await card("flowTarget").getAttribute("data-dependency-target"),
    "",
  );
  await page.locator(".canvas").click({ position: { x: 5, y: 5 } });
  await badges.first().waitFor({ state: "detached" });
  const source = card("flowSource");
  const before = await source.getAttribute("transform");
  const b = await source.boundingBox();
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width / 2 + 30, b.y + b.height / 2 + 25, {
    steps: 5,
  });
  await page.mouse.up();
  assert.notEqual(await source.getAttribute("transform"), before);
  const saved = await reopen(page, "local", 4, [], original.flowSource);
  assert.deepEqual(saved.view.hide.ids, ["n4"]);
  assert.ok(saved.view.edit.pins.n0);
  await page.locator("details.download > summary").click();
  await page.getByRole("button", {name:"すべて再表示",exact:true}).click();
  await card("extra").waitFor();
  await page.getByText("図を編集", { exact: true }).click();
  await page.getByLabel("外部システム名").fill("DUMMY_EXTERNAL");
  await page.getByRole("button", { name: "外部追加" }).click();
  await page.getByText("グループ作成", { exact: true }).click();
  await page.locator('input[name="title"]').fill("DUMMY_GROUP");
  for (const id of ["n0", "n1"])
    await page.locator('input[name="member"][value="' + id + '"]').check();
  await page.getByRole("button", { name: "グループ化", exact: true }).click();
  await page.getByRole("button", { name: "折りたたむ", exact: true }).click();
  await page.getByText("図を編集", { exact: true }).click();
  await page.getByLabel("構成図の詳細度").selectOption("1");
  await page.locator('.canvas g[aria-label*="DUMMY_GROUP"]').waitFor();
  const count = await page.locator(".canvas g[data-index]").count();
  assert.ok(count >= 2);
  for (const level of ["team", "external", "public"]) {
    const snap = await reopen(page, level, count, [
      "DUMMY_EXTERNAL",
      "DUMMY_GROUP",
      "synthetic.tf",
      "flowMiddle",
    ]);
    assert.equal(snap.view, undefined);
    assert.equal(snap.sharedLinks.filter((link) => link.conditional).length, 1);
  }
  // Cancelled investigations save partial runs, ordinary cancellations do not.
  await page.route(origin + "/api/jobs", (route) =>
    route.fulfill({ json: { job: "review" } }),
    { times: 1 },
  );
  await page.route(origin + "/api/jobs/review", (route) => {
    mock.history.runs.unshift({ ...mock.history.runs[0], id: 3, partial: 1 });
    return route.fulfill({
      json: { job: "review", run: 3, status: "cancelled", resumable: false },
    });
  });
  await page.getByRole("button", { name: "▷　解析を実行" }).click();
  const menu = page.getByLabel(historyLabel);
  await menu.locator('option[value="3"]').waitFor({ state: "attached" });
  assert.equal(await menu.inputValue(), "2");
  assert.match(await menu.locator('option[value="3"]').innerText(), /部分/);
  assert.deepEqual(errors, []);
  console.log(
    "Passed minimap, center, compact hidden view and original layout restoration, direct dependencies, clear, drag, HTML round trips, four shared levels, draw.io XML and cancelled history refresh",
  );
  await page.close();
}

async function main() {
  const files = port ? null : assets();
  const browser = await chromium.launch({
    channel,
    headless: true,
    args: ["--disable-background-networking", "--disable-component-update"],
  });
  try {
    if (!port && !flags["measure-only"]) await smoke(browser, files);
    if (!flags.smoke) await measure(browser, files);
  } finally {
    await browser.close();
  }
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
