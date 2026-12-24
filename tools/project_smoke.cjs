const { chromium } = require("playwright");
const assert = require("node:assert/strict");
assert.match(process.argv[2], /^\d{1,5}$/);
const root = "http://127.0.0.1:" + process.argv[2];
(async () => {
  const browser = await chromium.launch({ channel: "msedge" });
  let page;
  const errors = [];
  async function open(path = "/") {
    page = await browser.newPage({
      viewport: { width: 1500, height: 988 },
      locale: "ja-JP",
    });
    page.setDefaultTimeout(6200);
    await page.route("**/*", (r) =>
      r
        .request()
        .url()
        .startsWith(root + "/")
        ? r.continue()
        : r.abort(),
    );
    page.on("pageerror", (e) => errors.push(e.name));
    page.on("response", (r) => {
      if (r.status() >= 400) {
        errors.push(new URL(r.url()).pathname + " " + r.status());
      }
    });
    await page.goto(root + path);
  }
  const button = (name, where = page) =>
    where.getByRole("button", { name, exact: typeof name === "string" });
  const label = (name) => page.getByLabel(name, { exact: true });
  const row = (id) => page.locator('.project-entry[aria-label="' + id + '"]');
  const cards = () => page.locator(".canvas g[data-index]");
  const waitCount = async (l, n) => {
    const end = Date.now() + 5000;
    while (Date.now() < end && (await l.count()) !== n)
      await page.waitForTimeout(90);
    assert.equal(await l.count(), n);
  };
  const waitSave = () =>
    page.waitForResponse(
      (r) =>
        r.request().method() === "PUT" &&
        r.url().endsWith("/api/edits") &&
        r.ok(),
    );
  const first = () => button(/最初の解析/);
  const filter = () => button(/^絞り込み/).first();
  try {
    await open();
    await page.locator(".project-id input").fill("alpha");
    await label("リポジトリ ID").fill("site");
    await page.getByPlaceholder(/examples\/orders/).fill("site");
    await label("解析時に AWS と照合する").check();
    await page.getByPlaceholder("12桁").fill("123456789012");
    await page.getByPlaceholder("ap-northeast-1").fill("ap-northeast-1");
    await page.getByPlaceholder("プロファイル名").fill("test");
    await button("保存して開く").click();
    await first().waitFor();
    await button("AWS・AI 設定").click();
    await page.getByPlaceholder("プロファイル名").waitFor();
    assert.equal(
      await page.getByRole("combobox", { name: "取得方法" }).inputValue(),
      "local",
    );
    assert.equal(await label("AWS プロファイル").inputValue(), "test");
    await label("AWS プロファイル").fill("changed");
    await button("設定を保存").click();
    await page
      .getByText("設定を保存しました。通常の解析では AI を使いません。")
      .waitFor();
    await button("閉じる").click();
    await first().click();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    console.log("created, first analysis, 4 cards ok");
    const work = page.getByRole("dialog", { name: "図の調整" });
    const adjust = (name) => button(name, work);
    await button("図を調整").click();
    await waitCount(work.locator(".canvas g[data-index]"), 4);
    await adjust("全選択").click();
    await adjust("固定").click();
    await adjust("調整前を表示").click();
    await adjust("調整後を表示").click();
    await adjust("案を破棄").click();
    await adjust("固定").click();
    await adjust("まとめて保存").click();
    await work.getByText("まとめて保存しました。").waitFor();
    await adjust("閉じる").click();
    await page.reload();
    await label("構成図の詳細度").selectOption("4");
    await button("図を調整").click();
    await adjust("適用前に戻す").click();
    await work.getByText("適用前に戻しました。").waitFor();
    await adjust("閉じる").click();
    console.log("proposal, discard, apply, reload and restore ok");
    for (const tab of ["リソース一覧", "構成図"]) {
      await button(tab).click();
      const results =
        tab === "構成図" ? cards() : page.locator(".resource-table tbody tr");
      await waitCount(results, 4);
      await filter().click();
      await button("全選択").click();
      await button("全解除").click();
      await button("サービス").click();
      const s3 = page
        .locator(".choice-items label")
        .filter({ hasText: /S3/ })
        .locator("input");
      await s3.uncheck();
      await waitCount(results, 2);
      await label("候補を検索").fill("S3");
      await button("全選択").click();
      await waitCount(results, 4);
      await button("全解除").click();
      await waitCount(results, 2);
      await label("候補を検索").fill("");
      await button("全解除").click();
      await waitCount(results, 0);
      await button("全選択").click();
      await waitCount(results, 4);
      await page.keyboard.press("Escape");
      console.log("filters pass", tab);
    }
    await cards().nth(0).click();
    await cards()
      .nth(1)
      .click({ modifiers: ["Control"] });
    await page.locator(".edits>summary").click();
    await Promise.all([waitSave(), button("まとめて非表示").click()]);
    await waitCount(cards(), 2);
    await page.close();
    await open("/p/alpha/");
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 2);
    await button("プロジェクト").click();
    await row("alpha").getByText("解析済み", { exact: true }).waitFor();
    console.log("server re-open and dashboard ok");
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      button("設定をエクスポート", row("alpha")).click(),
    ]);
    const file = await download.path();
    const blob = require("node:fs").readFileSync(file);
    const exported = JSON.parse(blob);
    assert.equal(exported.project.aws.profile, "changed");
    assert(!("revision" in exported.project));
    await button("複製", row("alpha")).click();
    await label("複製先のプロジェクト ID").fill("beta");
    await button("複製して開く").click();
    await first().click();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    await button("プロジェクト").click();
    await row("beta").waitFor();
    await label("プロジェクト設定ファイル").setInputFiles({
      name: "test.json",
      mimeType: "application/json",
      buffer: blob,
    });
    await page.locator(".project-id input").fill("gamma");
    await button("保存して開く").click();
    await first().waitFor();
    await button("プロジェクト").click();
    await button("削除", row("beta")).click();
    await button("プロジェクトを削除").click();
    await row("beta").waitFor({ state: "detached" });
    await row("alpha").waitFor();
    await button("編集・更新", row("gamma")).click();
    await page.getByPlaceholder("プロファイル名").fill("other");
    await button("保存して開く").click();
    await first().waitFor();
    await button("AWS・AI 設定").click();
    await page.getByPlaceholder("プロファイル名").waitFor();
    assert.equal(await label("AWS プロファイル").inputValue(), "other");
    assert.deepEqual(errors, []);
    console.log(
      "duplicate/isolation, export/import, delete, edit and reopen ok",
    );
  } catch (e) {
    console.error(String(e).slice(0, 600), errors);

    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
