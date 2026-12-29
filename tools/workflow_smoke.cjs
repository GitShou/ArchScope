// Exercise user-visible operations on fixed, static inputs only. No project code is run.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
assert.match(process.argv[2], /^\d{1,5}$/);
const root = "http://127.0.0.1:" + process.argv[2];
const baseline = process.argv.includes("--baseline");

async function check(browser, repo, term) {
  const page = await browser.newPage({
    viewport: { width: 1500, height: 980 },
    locale: "ja-JP",
  });
  const failures = [];
  const stats = {
    switches: 0,
    repeatedSearch: 0,
    repeatedSequence: 0,
    diagramReselections: 0,
    changes: 0,
  };
  page.setDefaultTimeout(15000);
  page.on("pageerror", (e) => failures.push(e.name));
  page.on("response", (r) => {
    if (!r.ok() && r.status() >= 400) failures.push(r.status());
  });
  await page.route("**/*", (r) => {
    if (new URL(r.request().url()).origin === root) return r.continue();
    failures.push("external");
    return r.abort();
  });
  const button = (name, scope = page) =>
    scope.getByRole("button", { name, exact: typeof name === "string" });
  const label = (name) => page.getByLabel(name, { exact: true });
  const clickTab = async (name) => {
    await button(name, page.locator(".app-tabs")).click();
    stats.switches++;
  };
  const selected = label("解析履歴");
  const panel = page.getByRole("dialog", { name: "図の調整" });
  const edit = (name) => button(name, panel);
  const diagram = label("表示する図");
  await page.goto(root + "/");
  if (repo !== "legacy-orders") await button(/＋ 新規作成/).click();
  await page.locator(".project-id input").fill("sample-" + repo);
  await label("リポジトリ ID").fill("web");
  await page.getByPlaceholder(/examples\/orders/).fill(repo);
  await button("保存して開く").click();
  await button(/最初の解析/).click();
  await selected.waitFor();
  const first = await selected.inputValue();
  await label("構成図の詳細度").selectOption("4");
  await clickTab("ソース解析");
  const query = label("API・呼び出し元を検索");
  const routes = page.locator(".source-menu button");
  await routes.first().waitFor();
  if (repo === "legacy-orders") {
    assert.equal(await routes.count(), 7);
    await query.fill("close-day.js");
    await routes.first().waitFor();
    assert.ok((await routes.count()) < 7);
    await page
      .locator(".source-step")
      .filter({ hasText: /orders/ })
      .first()
      .waitFor();
  }
  await query.fill(term);
  await routes.first().waitFor();
  await routes.last().click();
  const route = page.locator('.source-menu button[aria-pressed="true"]');
  const expected = await route.textContent();
  const sequence = button("シーケンス図");
  await sequence.click();
  await page.locator(".source-citation button").first().click();
  stats.switches++;
  await page
    .getByText(/ソース解析の参照箇所/)
    .first()
    .waitFor();
  await clickTab("ソース解析");
  if ((await query.inputValue()) !== term) {
    stats.repeatedSearch++;
    await query.fill(term);
  }
  if ((await route.textContent()) !== expected) {
    stats.changes++;
    await routes.last().click();
  }
  if ((await sequence.getAttribute("aria-pressed")) !== "true") {
    stats.repeatedSequence++;
    await sequence.click();
  }
  assert.ok((await route.textContent()) === expected);
  await clickTab("構成図");
  await button("図を調整").click();
  await panel.getByText("複製・過去の図から引き継ぐ", { exact: true }).click();
  await label("新しい図の名前").fill("説明用");
  await edit("新しい図を確認").click();
  await edit("この内容で作成").click();
  await diagram
    .locator("option:checked")
    .filter({ hasText: "説明用" })
    .waitFor({ state: "attached" });
  await panel
    .locator("header")
    .getByText(/説明用/)
    .waitFor();
  await panel.locator(".canvas g[data-index]").first().click();
  await edit("固定").click();
  await edit("調整前を表示").waitFor();
  await edit("案を破棄").click();
  await edit("固定").click();
  await edit("まとめて保存").click();
  await panel.getByText("まとめて保存しました。").waitFor();
  await edit("閉じる").click();
  await clickTab("リソース一覧");
  await clickTab("構成図");
  async function reopen() {
    await button("図を調整").click();
    await diagram
      .locator("option")
      .filter({ hasText: "説明用" })
      .waitFor({ state: "attached" });
    if ((await diagram.locator("option:checked").textContent()) !== "説明用") {
      stats.diagramReselections++;
      await diagram.selectOption({ label: "説明用" });
    }
    await panel
      .locator("header")
      .getByText(/説明用/)
      .waitFor();
    await edit("閉じる").click();
  }
  await reopen();
  await button(/解析を実行/)
    .first()
    .click();
  await selected.locator("option").nth(1).waitFor({ state: "attached" });
  assert.notEqual(await selected.inputValue(), first);
  await button("図を調整").click();
  await diagram.waitFor();
  assert.equal(await diagram.inputValue(), "work");
  await edit("閉じる").click();
  await clickTab("履歴比較");
  await selected.selectOption(first);
  await clickTab("構成図");
  await reopen();
  await clickTab("ソース解析");
  await routes.first().waitFor();
  assert.equal(await selected.inputValue(), first);
  console.log(repo, stats);
  if (!baseline) {
    assert.equal(await query.inputValue(), term);
    assert.equal(
      stats.repeatedSearch +
        stats.repeatedSequence +
        stats.diagramReselections +
        stats.changes,
      0,
    );
  }
  if (!baseline) {
    await button("絞り込みを解除").click();
    assert.equal(await sequence.getAttribute("aria-pressed"), "true");
    await query.fill(term);
    await routes.last().click();
    await button(/を構成図で確認/)
      .first()
      .click();
    await page
      .locator(".app-tabs button.active")
      .filter({ hasText: "構成図" })
      .waitFor();
    assert.equal(await selected.inputValue(), first);
  }
  assert.deepEqual(failures, []);
  await page.close();
}
(async () => {
  const browser = await chromium.launch({ channel: process.env.UI_BROWSER || "msedge" });
  try {
    await check(browser, "legacy-orders", "orders");
    if (process.argv.includes("--public")) {
      await check(browser, "formbricks", "route.ts");
      await check(browser, "eccube", "dtb_order");
    }
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e.stack?.slice(0, 550));
  process.exitCode = 1;
});
