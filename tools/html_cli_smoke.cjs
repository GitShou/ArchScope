// Run after npm run build. Pass the built archscope entry point as argv[2].
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { execFileSync } = require("node:child_process");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright");

async function verify(browser, file, level) {
  const page = await browser.newPage({
    viewport: { width: 1400, height: 990 },
  });
  page.setDefaultTimeout(8500);
  const failures = [];
  page.on("pageerror", (e) => failures.push(e.name));
  const url = pathToFileURL(file).href;
  await page.route("**/*", (r) => {
    if (r.request().url() === url) return r.continue();
    failures.push("network");
    return r.abort();
  });
  await page.context().setOffline(true);
  await page.goto(url);
  const cards = page.locator(".canvas svg g[data-index]");
  const count = (n) =>
    page.waitForFunction(
      (expected) =>
        document.querySelectorAll(".canvas svg g[data-index]").length ===
        expected,
      n,
    );
  const label = (name) => page.getByLabel(name, { exact: true });
  await cards.first().waitFor();
  assert.equal(await page.locator(".guide-link").count(), 0);
  const depth = label("構成図の詳細度");
  const mode = label("構成図の種類");
  assert.equal(await depth.inputValue(), level === "local" ? "2" : "4");
  if (level === "local") {
    assert.equal(await mode.inputValue(), "1");
    await mode.selectOption("0");
  } else {
    assert.equal(await mode.count(), 0);
    const source = await page.locator("#archscope-snapshot").textContent();
    assert.doesNotMatch(
      source,
      /private-stack|secret-physical|WorkerAlpha|FilesBeta|DemoQueue/,
    );
    assert.equal(await page.locator(".download").count(), 0);
  }
  await depth.selectOption("4");
  await count(3);
  const positions = () => cards.evaluateAll((items) =>
    Object.fromEntries(items.map((item) => [
      item.getAttribute("aria-label"),
      item.getAttribute("transform"),
    ])),
  );
  const areaInDiagram = () => page.locator(".canvas svg").evaluate(({ viewBox }) =>
    viewBox.baseVal.width * viewBox.baseVal.height,
  );
  const original = await positions();
  const fullArea = await areaInDiagram();
  await page.getByRole("button", { name: "非表示", exact: true }).click();
  const picker = page.getByRole("group", { name: "非表示にするリソース" });
  await picker.getByRole("button", { name: "リソース名", exact: true }).click();
  await picker.getByLabel("候補を検索").fill(
    level === "local" ? "WorkerAlpha" : "Lambda",
  );
  assert.deepEqual(await positions(), original);
  const target = picker.getByRole("checkbox");
  assert.equal(await target.count(), 1);
  await target.check();
  await count(2);
  const remaining = await positions();
  const hidden = level === "local" ? /WorkerAlpha/ : /Lambda/;
  assert.deepEqual(
    Object.keys(remaining).sort(),
    Object.keys(original).filter((name) => !hidden.test(name)).sort(),
  );
  assert.ok(await areaInDiagram() < fullArea, "The visible pair must fit in a smaller drawing");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "すべて再表示", exact: true }).click();
  await count(3);
  assert.deepEqual(await positions(), original);
  assert.equal(await areaInDiagram(), fullArea);
  const canvas = page.locator(".canvas");
  const image = canvas.locator("svg").first();
  const before = await image.boundingBox();
  await page.getByRole("button", { name: "拡大", exact: true }).click();
  const zoomed = await image.boundingBox();
  assert(zoomed.width > before.width);
  const area = await canvas.boundingBox();
  const cx = area.x + area.width / 2,
    cy = area.y + area.height / 2;
  await page.mouse.move(cx, cy);
  await page.mouse.down({ button: "middle" });
  await page.mouse.move(cx - 95, cy - 45, { steps: 6 });
  await page.mouse.up({ button: "middle" });
  const panned = await image.boundingBox();
  assert(Math.abs(panned.x - zoomed.x) > 40);
  assert.deepEqual(failures, []);
  await page.close();
}

async function run() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "archscope-html-"));
  let browser;
  try {
    const repo = path.join(dir, "repo");
    fs.mkdirSync(repo);
    fs.writeFileSync(
      path.join(repo, "private-stack.yaml"),
      [
        "Resources:",
        "  WorkerAlpha:",
        "    Type: AWS::Lambda::Function",
        "  FilesBeta:",
        "    Type: AWS::S3::Bucket",
        "    Properties:",
        "      BucketName: secret-physical",
        "  DemoQueue:",
        "    Type: AWS::SQS::Queue",
      ].join("\n"),
    );
    const levels = ["local", "external"];
    for (const level of levels) {
      const data = execFileSync(
        process.argv[2] || "archscope",
        [
          "html",
          "--repo",
          repo,
          "--output",
          path.join(dir, level + ".html"),
          "--mode",
          "aws",
          "--depth",
          "2",
          "--level",
          level,
        ],
        { encoding: "utf8", timeout: 30000, windowsHide: true },
      );
      assert.equal(JSON.parse(data).resources, 3);
    }
    browser = await chromium.launch({
      channel: process.env.UI_BROWSER || "chrome",
    });
    for (const level of levels)
      await verify(browser, path.join(dir, level + ".html"), level);
    console.log(
      "offline local and redacted CLI HTML, view, depth, hide and restore, zoom and pan ok",
    );
  } finally {
    await browser?.close();
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
run().catch((error) => {
  console.error(error.stack?.slice(0, 550));
  process.exitCode = 1;
});
