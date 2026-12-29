const { chromium } = require("playwright");
const assert = require("node:assert/strict");
assert.match(process.argv[2], /^\d{1,5}$/);
const root = "http://127.0.0.1:" + process.argv[2];
(async () => {
  const browser = await chromium.launch({ channel: process.env.UI_BROWSER || "msedge" });
  let page;
  const errors = [];
  const forbidden = [
    "PRIVATE_DIAGRAM_MARKER",
    "PRIVATE_ROLE_MARKER",
    "UNSAVED_PROPOSAL_MARKER",
  ];
  function inspect(value) {
    if (forbidden.some((marker) => value.includes(marker)))
      errors.push("unexpected private value");
  }
  let delayed = false;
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
    page.on("console", (m) => inspect(m.text()));
    page.on("response", (r) => {
      if (
        delayed &&
        r.status() === 409 &&
        r.url().endsWith("/api/mcp/render")
      ) {
        delayed = false;
        return;
      }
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
    // Layout can replace all SVG groups between frames. Require a stable
    // result and assert that sample, not a separate asynchronous read.
    const end = Date.now() + 10000;
    let count,
      stable = 0;
    do {
      count = await l.count();
      stable = count === n ? stable + 1 : 0;
      if (stable === 2) return;
      await page.waitForTimeout(90);
    } while (Date.now() < end);
    assert.fail("expected stable count " + n + ", observed " + count);
  };
  const waitSave = () =>
    page.waitForResponse(
      (r) =>
        r.request().method() === "PUT" &&
        r.url().endsWith("/api/edits") &&
        r.ok(),
    );
  const first = () => button(/最初の解析/);
  const filter = () => page.locator(".resource-picker > button");
  async function checkChoiceOrder() {
    const modes = page.locator(".resource-choices .choice-mode button");
    await modes.first().waitFor();
    assert.deepEqual(await modes.allTextContents(), [
      "リソース種別",
      "リソース名",
      "サービス",
    ]);
    assert.equal(await modes.first().getAttribute("aria-pressed"), "true");
  }
  async function checkGuide(scope = page) {
    const link = scope.getByRole("link", { name: "操作ガイド", exact: true });
    assert.equal(await link.getAttribute("href"), "/guide.html");
    assert.equal(await link.getAttribute("rel"), "noopener noreferrer");
    const original = page.url();
    const [guide] = await Promise.all([
      page.waitForEvent("popup"),
      link.click(),
    ]);
    try {
      await guide.waitForLoadState("load");
      assert.equal(guide.url(), root + "/guide.html");
      assert.equal(await guide.evaluate(() => window.opener === null), true);
      assert.equal(await guide.locator('meta[name="session"]').count(), 0);
      // Exercise the inline script with the HTTP response policy in force.
      await guide.locator("#find").click();
      await guide.locator("#query").fill("全解除");
      await guide.locator("#hits a").first().click();
      await guide.locator("#how-except .opengallery").click();
      await guide.locator("#viewer[open] #close").click();
      const [sample] = await Promise.all([
        guide.waitForEvent("download"),
        guide.locator("#sample").click(),
      ]);
      assert.equal(sample.suggestedFilename(), "orders.zip");
      assert.equal(await sample.failure(), null);
    } finally {
      await guide.close();
    }
    assert.equal(page.url(), original);
  }
  async function checkOperations() {
    const dialog = page.getByRole("dialog", { name: "プロジェクトの運用" });
    const action = (name) => button(name, dialog);
    const records = dialog
      .getByRole("table", { name: "実行記録" })
      .locator("tbody tr");
    await page.route(
      "**/p/beta/api/jobs/log",
      async (route) => {
        const response = await route.fetch();
        const json = await response.json();
        for (const event of json.events) event.message = forbidden[0];
        await route.fulfill({ response, json });
      },
      { times: 1 },
    );
    await button("運用").click();
    await waitCount(records, 2);
    assert.equal(await records.filter({ hasText: "#1" }).count(), 1);
    assert.equal(await records.filter({ hasText: "#2" }).count(), 1);
    assert(!(await dialog.innerText()).includes(forbidden[0]));
    const read = async () => {
      const [download] = await Promise.all([
        page.waitForEvent("download"),
        action("実行ログ JSON を保存").click(),
      ]);
      assert.equal(download.suggestedFilename(), "archscope-diagnostics.json");
      const raw = require("node:fs").readFileSync(
        await download.path(),
        "utf8",
      );
      inspect(raw);
      assert.doesNotMatch(
        raw,
        /archscope-sample-files|123456789012|ap-northeast-1|changed|profile|registration/,
      );
      return JSON.parse(raw);
    };
    const before = await read();
    assert(before.cache.graphs > 0);
    assert.deepEqual(
      before.events.map((e) => e.status),
      ["completed", "completed"],
    );
    await action("キャッシュを削除").click();
    await action("キャンセル").click();
    await action("更新").click();
    assert.deepEqual(await read(), before);
    await action("キャッシュを削除").click();
    const deleted = page.waitForResponse(
      (r) =>
        r.request().method() === "DELETE" &&
        r.url().endsWith("/p/beta/api/cache") &&
        r.ok(),
    );
    await action("削除する").click();
    await deleted;
    await dialog.getByText("キャッシュを削除しました。").waitFor();
    assert(await action("キャッシュを削除").isDisabled());
    await page.keyboard.press("Escape");
    await page.reload();
    await waitCount(label("解析履歴").locator("option"), 2);
    await button("運用").click();
    await waitCount(records, 2);
    const after = await read();
    for (const field of [
      "graphs",
      "bytes",
      "files",
      "syntax_bytes",
      "inventories",
    ])
      assert.equal(after.cache[field], 0);
    assert.deepEqual(after.events, before.events);
    await action("閉じる").click();
    console.log(
      "diagnostic redaction, cache cancellation and deletion with retained history ok",
    );
  }
  async function checkVerification() {
    await button("AWS 照合").click();
    const panel = page.getByRole("region", { name: "設計と実 AWS の差分図" });
    await panel.getByText(/2026-01-01T01:23:45Z/).waitFor();
    await button(/存在確認 1/, panel).click();
    const link = page.getByRole("link", { name: "AWS コンソールで開く" });
    const href =
      "https://s3.console.aws.amazon.com/s3/buckets/archscope-sample-files?region=ap-northeast-1";
    assert.equal(await link.getAttribute("href"), href);
    assert.equal(await link.getAttribute("rel"), "noopener noreferrer");
    assert.equal(await link.getAttribute("target"), "_blank");
    await button(/Files/, panel).click();
    await page
      .locator(".app-tabs button.active")
      .filter({ hasText: "構成図" })
      .waitFor();
    assert.equal(await link.getAttribute("href"), href);
    await button("リソース一覧").click();
    await page
      .locator(".resource-table tbody tr")
      .filter({ hasText: "Files" })
      .first()
      .click();
    assert.equal(await link.getAttribute("href"), href);
    await button("構成図").click();
  }
  async function checkFolderPicker() {
    const path = page.getByPlaceholder(/examples\/orders/);
    const id = page.locator(".project-id input");
    const choose = async (expected) => {
      const [response] = await Promise.all([
        page.waitForResponse(
          (r) =>
            r.request().method() === "POST" &&
            r.url() === root + "/api/projects/folder",
        ),
        button("フォルダーを選択").click(),
      ]);
      assert.equal(response.status(), 200);
      assert.deepEqual(await response.json(), { path: expected });
      await button("フォルダーを選択").waitFor();
    };
    await path.fill("入力済みのパス");
    const opened = Promise.withResolvers();
    const close = Promise.withResolvers();
    await page.route(
      "**/api/projects/folder",
      async (route) => {
        opened.resolve();
        await close.promise;
        await route.fulfill({ json: { path: "" } });
      },
      { times: 1 },
    );
    await button("フォルダーを選択").click();
    await opened.promise;
    try {
      await button("選択をキャンセル").waitFor();
      assert(await button("保存して開く").isDisabled());
    } finally {
      close.resolve();
    }
    await button("フォルダーを選択").waitFor();
    assert(await button("保存して開く").isEnabled());
    await choose("");
    assert.equal(await path.inputValue(), "入力済みのパス");
    assert.equal(await id.inputValue(), "");
    const waitPicker = (visible) =>
      page.waitForFunction(
        async (state) =>
          (await (await fetch("/test-picker-open")).json()) === state,
        visible,
      );
    for (const refresh of [false, true]) {
      await button("フォルダーを選択").click();
      await waitPicker(true);
      assert(await button("保存して開く").isDisabled());
      if (refresh) await page.reload();
      else await button("選択をキャンセル").click();
      await waitPicker(false);
      await button("フォルダーを選択").waitFor();
      if (!refresh) {
        assert.equal(await path.inputValue(), "入力済みのパス");
        assert(await button("保存して開く").isEnabled());
      }
    }
    await choose("site");
    assert.equal(await path.inputValue(), "site");
    assert.equal(await id.inputValue(), "site");
    console.log("folder picker cancel, path and project ID autofill ok");
  }
  async function checkLocalGitFailure() {
    // "site" contains a template but has no .git directory. Optional lookups
    // must not invalidate the local path or prevent the subsequent real save.
    const refs = page.locator(".project-refs");
    await refs.locator("summary").click();
    for (const kind of ["コミット", "ブランチ"]) {
      const start = errors.length;
      await button(kind + "一覧を取得", refs).click();
      await refs
        .getByRole("status")
        .filter({ hasText: kind + "一覧を取得できませんでした" })
        .waitFor();
      assert.deepEqual(errors.splice(start), ["/api/projects/git 422"]);
      assert.equal(
        await page.locator(".project-id input").inputValue(),
        "alpha",
      );
      assert.equal(await label("リポジトリ ID").inputValue(), "site");
      assert.equal(
        await page.getByPlaceholder(/examples\/orders/).inputValue(),
        "site",
      );
      assert(await button("保存して開く").isEnabled());
    }
  }
  try {
    await open();
    if (process.platform === "win32") await checkFolderPicker();
    const projectId = page.locator(".project-id input");
    await label("リポジトリ ID").fill("site");
    await page.getByPlaceholder(/examples\/orders/).fill("site");
    await projectId.fill("");
    await button("保存して開く").click();
    await page
      .getByRole("alert")
      .filter({ hasText: "プロジェクト ID を入力してください。" })
      .waitFor();
    await page.locator(".project-id input:focus").waitFor();
    await projectId.fill("alpha");
    await checkGuide();
    assert.equal(await page.locator(".project-id input").inputValue(), "alpha");
    await label("解析時に AWS と照合する").check();
    await page.getByPlaceholder("12桁").fill("123456789012");
    await page.getByPlaceholder("ap-northeast-1").fill("ap-northeast-1");
    await page.getByPlaceholder("プロファイル名").fill("test");
    // The initial history may resolve after the user has saved settings.
    const pending = Promise.withResolvers();
    const responseReady = Promise.withResolvers();
    await page.route(
      "**/p/alpha/api/runs",
      async (r) => {
        const response = await r.fetch();
        responseReady.resolve();
        await pending.promise;
        await r.fulfill({ response });
      },
      { times: 1 },
    );
    await checkLocalGitFailure();
    const [saved] = await Promise.all([
      page.waitForResponse(
        (r) =>
          r.request().method() === "POST" && r.url() === root + "/api/projects",
      ),
      button("保存して開く").click(),
    ]);
    assert(saved.ok());
    await responseReady.promise;
    console.log("local project opens after optional Git lookup failures");
    await button("AWS・AI 設定").click();
    await page.getByPlaceholder("プロファイル名").waitFor();
    assert.equal(
      await page.getByRole("combobox", { name: "取得方法" }).inputValue(),
      "local",
    );
    assert.equal(await label("AWS プロファイル").inputValue(), "test");
    await label("AWS プロファイル").fill("changed");
    await page.locator("summary").filter({ hasText: "図の共有" }).click();
    await label("このプロジェクトで MCP を使う設定を保存する").check();
    await button("設定を保存").click();
    await page
      .getByText("設定を保存しました。通常の解析では AI を使いません。")
      .waitFor();
    await button("閉じる").click();
    pending.resolve();
    await page
      .getByRole("region", { name: "通常の解析の AWS 照合先" })
      .getByText(/123456789012 ・ ap-northeast-1 ・ changed/)
      .waitFor();
    await first().click();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    await checkGuide();
    await waitCount(cards(), 4);
    {
      const outputMenu = page.locator(".download");
      const scope = label("出力範囲");
      const downloaded = [];
      const observe = (file) => downloaded.push(file.suggestedFilename());
      page.on("download", observe);
      await outputMenu.locator(":scope > summary").click();
      for (const [type, url] of [
        ["Excel", "**/api/runs/*/documents"],
        ["HTML", "**/app.js"],
      ]) {
        const wait = Promise.withResolvers();
        const entered = Promise.withResolvers();
        await page.route(
          url,
          async (route) => {
            entered.resolve();
            await wait.promise;
            await route.fulfill({ body: "stale" }).catch(() => {});
          },
          { times: 1 },
        );
        const pending = page.waitForEvent("requestfailed", (r) =>
          r.url().endsWith(type === "Excel" ? "/documents" : "/app.js"),
        );
        await scope.selectOption("local");
        await button(type, outputMenu).click();
        await entered.promise;
        await outputMenu.getByText(/を作成中です/).waitFor();
        await scope.selectOption("public");
        wait.resolve();
        await pending;
        await outputMenu
          .getByText(/を作成中です/)
          .waitFor({ state: "detached" });
        assert.ok(await button("HTML", outputMenu).isEnabled());
      }
      await scope.selectOption("local");
      await outputMenu.locator(":scope > summary").click();
      await cards().first().click();
      const editor = page.locator("details.editor");
      await editor.locator("summary").click();
      const annotationGate = Promise.withResolvers();
      await page.route(
        "**/api/runs/*/annotation",
        async (r) => {
          const response = await r.fetch();
          await annotationGate.promise;
          await r.fulfill({ response });
        },
        { times: 1 },
      );
      await label("表示名").fill("  TestName  ");
      await button("保存", editor).click();
      await editor.locator("input:disabled").waitFor();
      assert.ok(await label("コメント").isDisabled());
      annotationGate.resolve();
      await editor
        .locator("input[value=TestName]")
        .waitFor({ state: "attached" });
      if (!(await label("表示名").isVisible()))
        await editor.locator("summary").click();
      await label("表示名").fill("");
      await button("保存", editor).click();
      await editor.locator('input[value=""]').waitFor({ state: "attached" });
      await checkVerification();
      page.off("download", observe);
      assert.deepEqual(downloaded, []);
    }
    console.log(
      "obsolete downloads canceled, annotation response synchronized",
    );
    console.log(
      "settings saved during initial history read, first analysis, 4 cards ok",
    );
    // Re-attach on reload, then interrupt the same job. Its partial result
    // must be listed without taking over the complete result being viewed.
    const running = {
      job: "synthetic",
      status: "running",
      stage: "analysis",
      analysed: 0,
      reused: 0,
    };
    let interrupted = false;
    let jobState = running;
    let polls = 0;
    await page.route(
      "**/api/jobs",
      (r) => {
        assert.equal(r.request().method(), "GET");
        return r.fulfill({ json: running });
      },
      { times: 2 },
    );
    await page.route("**/api/jobs/synthetic", (r) => {
      if (++polls <= 3) return r.abort();
      return r.fulfill({ json: jobState });
    });
    await page.route(
      "**/api/jobs/synthetic/cancel",
      (r) => {
        interrupted = true;
        jobState = { ...running, status: "cancelled", run: 2 };
        return r.fulfill({ json: jobState });
      },
      { times: 1 },
    );
    await page.route(
      "**/api/runs",
      async (r) => {
        const response = await r.fetch();
        const json = await response.json();
        if (interrupted)
          json.runs.unshift({ ...json.runs[0], id: 2, partial: 1 });
        await r.fulfill({ response, json });
      },
      { times: 3 },
    );
    await page.reload();
    await button("状態を再取得").waitFor();
    assert.equal(polls, 2);
    assert.equal(await button("中断").count(), 0);
    assert(await button(/解析を実行/).isDisabled());
    await Promise.all([
      page.waitForResponse("**/api/jobs/synthetic"),
      button("状態を再取得").click(),
    ]);
    await button("中断").click();
    const history = label("解析履歴");
    await history.locator("option").nth(1).waitFor({ state: "attached" });
    assert.equal(await history.inputValue(), "1");
    await button("結果を表示").waitFor();
    // A completed job can outlive a failed history read. Retrying the read
    // must select its result once, without submitting another analysis.
    jobState = { ...running, status: "completed", run: 3 };
    const methods = [];
    await page.route(
      "**/api/jobs",
      (r) => {
        methods.push(r.request().method());
        return r.fulfill({ json: jobState });
      },
      { times: 2 },
    );
    await page.route(
      "**/api/runs",
      async (r) => {
        const response = await r.fetch();
        const json = await response.json();
        json.runs.unshift({ ...json.runs[0], id: 3 });
        await r.fulfill({ response, json });
      },
      { times: 1 },
    );
    await page.route("**/api/runs", (r) => r.abort(), { times: 1 });
    await page.route("**/api/runs/3", (r) => r.abort(), { times: 1 });
    await button("今回だけローカル解析").click();
    await button("状態を再取得").click();
    await button("履歴を再取得").waitFor();
    assert.equal(await history.inputValue(), "3");
    assert.deepEqual(methods, ["POST", "GET"]);
    assert.equal(await cards().count(), 0);
    await page.route("**/api/jobs", (r) => r.abort(), { times: 1 });
    await page.route("**/api/runs/1", (r) => r.abort(), { times: 1 });
    await page.reload();
    await button("履歴を再取得").click();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    await page.getByText(/解析ジョブの状態を取得できません/).waitFor();
    await button("状態を再取得").click();
    await page
      .getByText(/解析ジョブの状態を取得できません/)
      .waitFor({ state: "hidden" });
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    console.log(
      "scoped interruption, partial history and persistent job warning ok",
    );
    await button("解析の内訳").click();
    const guide = page.getByRole("dialog", { name: "解析の内訳" });
    await guide.getByText("内蔵 AI と推定の判定", { exact: true }).waitFor();
    await guide.getByText("図の調整と MCP", { exact: true }).waitFor();
    await button("非表示を解除して Lv.2 へ", guide).click();
    assert.equal(await label("構成図の種類").inputValue(), "0");
    assert.equal(await label("構成図の詳細度").inputValue(), "2");
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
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
    const chooseDiagram = label("表示する図");
    const copyDiagram = async (title, source) => {
      await work
        .getByText("複製・過去の図から引き継ぐ", { exact: true })
        .click();
      if (source) await label("複製元").selectOption({ label: source });
      await label("新しい図の名前").fill(title);
      await adjust("新しい図を確認").click();
      await adjust("この内容で作成").click();
      await work.locator("header").getByText(new RegExp(title)).waitFor();
      await chooseDiagram
        .locator("option:checked")
        .filter({ hasText: title })
        .waitFor({ state: "attached" });
    };
    // Private labels are saved on a different diagram. The local group draft
    // is deliberately discarded, so neither may be in a share or an export.
    await label("作成依存を表示").check();
    await button("図を調整").click();
    await copyDiagram(forbidden[0]);
    await work.locator(".canvas g[data-index]").first().click();
    await work.getByText("役割名と配置の履歴", { exact: true }).click();
    await label("この図での役割名").fill(forbidden[1]);
    await adjust("役割名を保存").click();
    await waitCount(work.locator('g[aria-label="PRIVATE_ROLE_MARKER"]'), 1);
    await adjust(/一括出力に追加（0\/12）/).click();
    await chooseDiagram.selectOption("work");
    await waitCount(work.locator(".canvas g[data-index]"), 4);
    await adjust("全選択").click();
    await label("新しいグループ名").fill(forbidden[2]);
    await adjust("グループ化").click();
    await adjust("案を破棄").click();
    await adjust("閉じる").click();
    await page.locator(".download > summary").click();
    const documents = page.getByRole("group", { name: "設計資料" });
    async function exportPair(level) {
      await button("この図を一括出力に追加", documents).click();
      await documents.getByText(/追加時点の2枚/).waitFor();
      await label("設計資料の用紙").selectOption("A3");
      const [request, download] = await Promise.all([
        page.waitForRequest(
          (r) =>
            r.method() === "POST" &&
            r.url().endsWith("/p/alpha/api/runs/1/documents"),
        ),
        page.waitForEvent("download", { timeout: 18000 }),
        button("4形式 ZIP", documents).click(),
      ]);
      const data = request.postDataJSON();
      assert.equal(data.format, "zip");
      assert.equal(data.level, level);
      assert.equal(data.paper, "A3");
      assert.equal(data.diagrams.length, 2);
      const [saved, current] = data.diagrams;
      assert(saved.saved.revision > 0 && saved.saved.diagram.startsWith("d-"));
      assert(!current.saved);
      for (const item of data.diagrams) {
        assert.equal(item.nodes.length, 4);
        assert(item.edges.length);
        assert(
          item.nodes.every((n) => Number.isFinite(n.x) && Number.isFinite(n.y)),
        );
      }
      assert.equal(
        download.suggestedFilename(),
        "archscope-1-" + level + ".zip",
      );
      const bytes = require("node:fs").readFileSync(await download.path());
      assert.equal(bytes.readUInt32LE(0), 0x04034b50);
      for (const ext of ["xlsx", "docx", "pptx", "pdf"])
        assert(bytes.includes("archscope." + ext));
      if (level === "local") {
        assert.equal(saved.title, forbidden[0]);
        assert(saved.nodes.some((n) => n.name === forbidden[1]));
        assert(!JSON.stringify(current).includes(forbidden[1]));
        assert(
          current.nodes.some((n) =>
            n.changes?.some(
              (c) =>
                c.instance === "archscope-test-worker" &&
                c.key === "MemorySize" &&
                c.design === "256" &&
                c.actual === "512",
            ),
          ),
        );
      } else {
        const body = request.postData();
        inspect(body);
        assert.doesNotMatch(
          body,
          /archscope-test-worker|archscope-sample-files|MemorySize|123456789012|ap-northeast-1|"changes"|AWS コンソール/,
        );
        if (level !== "team")
          assert.doesNotMatch(body, /"(Files|App|Queue|BucketPolicy)"/);
      }
    }
    await exportPair("local");
    for (const mode of ["team", "external", "public"]) {
      await label("出力範囲").selectOption(mode);
      assert.equal(await button("追加をすべて解除", documents).count(), 0);
      await page.locator(".download > summary").click();
      await button("図を調整").click();
      await chooseDiagram.selectOption({ label: forbidden[0] });
      await waitCount(work.locator('g[aria-label="PRIVATE_ROLE_MARKER"]'), 1);
      await adjust(/一括出力に追加（0\/12）/).click();
      await chooseDiagram.selectOption("work");
      await waitCount(work.locator(".canvas g[data-index]"), 4);
      await adjust("閉じる").click();
      await page.locator(".download > summary").click();
      await exportPair(mode);
      for (const format of ["JSON", "HTML"]) {
        const [file] = await Promise.all([
          page.waitForEvent("download"),
          button(format).click(),
        ]);
        const body = require("node:fs").readFileSync(await file.path(), "utf8");
        assert.ok(body.length);
        assert.ok(!body.includes("archscope-sample-files"));
        assert.ok(
          !body.includes(
            "https://s3.console.aws.amazon.com/s3/buckets/archscope-sample-files",
          ),
        );
        inspect(body);
      }
    }
    await page.locator(".download > summary").click();
    console.log(
      "private diagram, role and discarded draft excluded from shared JSON/HTML and paired design ZIP requests",
    );
    await label("構成図の詳細度").selectOption("2");
    await button("図を調整").click();
    await adjust("全選択").click();
    const mcpRequests = [];
    const observe = (request) => {
      if (request.url().includes("/api/mcp/"))
        mcpRequests.push(request.method());
    };
    page.on("request", observe);
    // Keep the host clipboard untouched throughout the example checks.
    await page.evaluate(() => {
      let copied = "";
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          async writeText(text) {
            copied = text;
          },
          async readText() {
            return copied;
          },
        },
      });
    });
    const example = work.getByText("MCP の起動例", { exact: true });
    await example.click();
    await work.getByText(/展開したフォルダーでの起動例/).waitFor();
    const launch = label("MCP の起動環境");
    for (const [choice, command] of [
      ["windows", ".\\ArchScope.exe --mcp"],
      ["python", "python -m archscope.diagram_mcp"],
    ]) {
      await launch.selectOption(choice);
      await adjust("起動例をコピー").click();
      assert.equal(
        await page.evaluate(() => navigator.clipboard.readText()),
        command + " --port " + process.argv[2],
      );
    }
    assert.equal(await label("MCP 一時キー").count(), 0);
    assert.deepEqual(mcpRequests, []);
    await example.click();
    page.off("request", observe);
    await page.evaluate(() => {
      delete navigator.clipboard;
    });
    console.log(
      "MCP launch examples copied without a key or automatic connection",
    );
    async function connect() {
      await adjust("選択範囲を共有").click();
      await work.getByText("接続情報", { exact: true }).click();
      const secret = await label("MCP 一時キー").inputValue();
      const child = require("node:child_process").spawn(
        process.argv[3],
        ["-B", "-m", "archscope.diagram_mcp", "--port", process.argv[2]],
        {
          windowsHide: true,
          env: { ...process.env, ARCHSCOPE_MCP_TOKEN: secret },
        },
      );
      let dirty = false;
      child.stderr.on("data", (chunk) => {
        if (chunk.length) dirty = true;
      });
      const closed = new Promise((resolve) => child.once("close", resolve));
      async function close() {
        if (!child.stdin.writableEnded) child.stdin.end();
        assert.equal(await closed, 0);
        assert.ok(!dirty);
      }
      try {
        const replies = require("node:readline")
          .createInterface({ input: child.stdout })
          [Symbol.asyncIterator]();
        let seq = 0;
        async function rpc(method, params, notify = false, rejected = false) {
          child.stdin.write(
            JSON.stringify({
              jsonrpc: "2.0",
              ...(!notify ? { id: ++seq } : {}),
              method,
              params,
            }) + "\n",
          );
          if (notify) return;
          const item = await replies.next();
          assert.ok(!item.done);
          inspect(item.value);
          const reply = JSON.parse(item.value);
          assert.equal(reply.id, seq);
          assert.ok(
            reply.result && !!reply.result.isError === rejected,
            method,
          );
          return reply.result;
        }
        const tool = async (name, args) =>
          JSON.parse(
            (await rpc("tools/call", { name, arguments: args })).content[0]
              .text,
          );
        await rpc("initialize", {
          protocolVersion: "2025-06-18",
          capabilities: {},
          clientInfo: { name: "fixture", version: "1" },
        });
        await rpc("notifications/initialized", {}, true);
        assert.equal((await rpc("tools/list", {})).tools.length, 5);
        const { nodes, view_id } = await tool("get_view", {});
        assert.ok(nodes.length >= 2);
        const ids = nodes.map((n) => n.id);
        assert.ok(!JSON.stringify(nodes).includes("alpha"));
        const reject = (name, args) =>
          rpc("tools/call", { name, arguments: args }, false, true);
        return { ids, view_id, tool, reject, close };
      } catch (e) {
        await close();
        throw e;
      }
    }
    const old = await connect();
    let stale;
    try {
      // End the stdio session during the first preview, before the browser's
      // measurement can reach the server. The delayed result must be rejected.
      delayed = true;
      await page.route(
        "**/api/mcp/render",
        async (r) => {
          await old.close();
          await r.continue();
        },
        { times: 1 },
      );
      stale = await old.tool("preview_edits", {
        view_id: old.view_id,
        ops: [{ kind: "pin", ids: [old.ids[0]] }],
      });
      await work.getByText(/共有を終了しました/).waitFor();
      assert.ok(!delayed);
      assert.ok(await adjust("案を破棄").isDisabled());
      await adjust("固定").click();
      await adjust("まとめて保存").click();
      await work.getByText("まとめて保存しました。").waitFor();
      await adjust("適用前に戻す").click();
      await work.getByText("適用前に戻しました。").waitFor();
    } finally {
      await old.close();
    }
    await adjust("全選択").click();
    const { tool, view_id, ids, close, reject } = await connect();
    try {
      assert.notEqual(view_id, old.view_id);
      assert.ok(ids.every((id) => !old.ids.includes(id)));
      await reject("inspect_neighborhood", { view_id, ids: [old.ids[0]] });
      await reject("submit_proposal", {
        view_id,
        proposal_id: stale.proposal_id,
      });
      await tool("inspect_neighborhood", { view_id, ids: ids.slice(0, 1) });
      console.log(
        "disconnect, delayed preview rejection, manual continuation and fresh aliases ok",
      );
      const preview = async (ops) => {
        const { proposal_id } = await tool("preview_edits", { view_id, ops });
        const ref = { proposal_id, view_id };
        for (let i = 0; i < 25; i++) {
          await page.waitForTimeout(200);
          const after = await tool("get_preview", ref);
          if (after.status === "ready") {
            assert.equal(after.blocked, 0);
            return ref;
          }
        }
        throw Error("No layout preview returned");
      };
      await preview([{ kind: "pin", ids: [ids[0]] }]);
      const proposal = await preview(
        ids.slice(0, 2).map((id) => ({ kind: "pin", ids: [id] })),
      );
      await tool("submit_proposal", proposal);
      await work.getByText(/提案を受信しました/).waitFor();
      await close();
      await work.getByText(/エージェントは切断済み/).waitFor();
      assert.equal(await label("MCP 一時キー").count(), 0);
      await work
        .getByRole("group", { name: "採用する操作" })
        .getByRole("checkbox")
        .last()
        .uncheck();
      await adjust("まとめて保存").click();
      await work.getByText("まとめて保存しました。").waitFor();
      await adjust("適用前に戻す").click();
      await work.getByText("適用前に戻しました。").waitFor();
    } finally {
      await close();
    }
    await adjust("閉じる").click();
    await label("構成図の詳細度").selectOption("4");
    console.log("stdio MCP, preview, refine, partial adoption and undo ok");
    await button("図を調整").click();
    await copyDiagram("移行説明");
    await work.locator(".canvas g[data-index]").first().click();
    await work.getByText("役割名と配置の履歴", { exact: true }).click();
    await label("この図での役割名").fill("業務の入口");
    await adjust("役割名を保存").click();
    const roleCard = work.locator('g[aria-label="業務の入口"]');
    await waitCount(roleCard, 1);
    await copyDiagram("障害調査");
    await waitCount(roleCard, 1);
    await roleCard.click();
    await work.getByText("役割名と配置の履歴", { exact: true }).click();
    await label("この図での役割名").fill("監視対象");
    await adjust("役割名を保存").click();
    await waitCount(work.locator('g[aria-label="監視対象"]'), 1);
    await chooseDiagram.selectOption({ label: "移行説明" });
    await waitCount(roleCard, 1);
    await adjust("閉じる").click();
    await page.reload();
    await label("構成図の詳細度").selectOption("4");
    await button("図を調整").click();
    await chooseDiagram.selectOption({ label: "障害調査" });
    await waitCount(work.locator('g[aria-label="監視対象"]'), 1);
    await adjust("閉じる").click();
    await button(/解析を実行/)
      .first()
      .click();
    await button(/解析を実行/)
      .first()
      .waitFor();
    await waitCount(cards(), 4);
    await checkVerification();
    await button("図を調整").click();
    await copyDiagram("移行説明", "解析 #1 ・ 移行説明");
    await waitCount(roleCard, 1);
    await copyDiagram("障害調査", "解析 #1 ・ 障害調査");
    await waitCount(work.locator('g[aria-label="監視対象"]'), 1);
    await adjust("閉じる").click();
    console.log(
      "two named diagrams and roles isolated after reload and reanalysis",
    );
    await button("リソース一覧").click();
    const listRows = page.locator(".resource-table tbody tr");
    await waitCount(listRows, 4);
    await filter().click();
    await checkChoiceOrder();
    await button("全選択").click();
    await button("全解除").click();
    await button("サービス").click();
    const s3 = page
      .locator(".choice-items label")
      .filter({ hasText: /S3/ })
      .locator("input");
    await s3.uncheck();
    await waitCount(listRows, 2);
    await label("候補を検索").fill("S3");
    await button("全選択").click();
    await waitCount(listRows, 4);
    await button("全解除").click();
    await waitCount(listRows, 2);
    await label("候補を検索").fill("");
    await button("全解除").click();
    await waitCount(listRows, 0);
    await button("全選択").click();
    await waitCount(listRows, 4);
    await page.keyboard.press("Escape");

    await button("構成図").click();
    await waitCount(cards(), 4);
    const geometry = () =>
      cards().evaluateAll((nodes) =>
        Object.fromEntries(
          nodes.map((n) => [
            n.getAttribute("aria-label"),
            n.getAttribute("transform"),
          ]),
        ),
      );
    const area = () => page.locator(".canvas svg").evaluate(({ viewBox }) =>
      viewBox.baseVal.width * viewBox.baseVal.height,
    );
    const original = await geometry();
    const originalArea = await area();
    const mode = label("構成図の種類");
    const depth = label("構成図の詳細度");
    await filter().click();
    const hiddenChoices = page.getByRole("group", {
      name: "非表示にするリソース",
    });
    await hiddenChoices.waitFor();
    await checkChoiceOrder();
    await button("リソース名", hiddenChoices).click();
    const query = label("候補を検索");
    await query.fill("Files");
    assert.deepEqual(await geometry(), original);
    await button("全選択", hiddenChoices).click();
    await waitCount(cards(), 3);
    const { Files: removed, ...remaining } = original;
    assert.ok(removed);
    assert.deepEqual(Object.keys(await geometry()).sort(), Object.keys(remaining).sort());
    await button("全解除", hiddenChoices).click();
    await waitCount(cards(), 4);
    assert.deepEqual(await geometry(), original);
    await button("サービス", hiddenChoices).click();
    assert.equal(await s3.isChecked(), false);
    await s3.check();
    await waitCount(cards(), 2);
    assert.deepEqual(Object.keys(await geometry()).sort(), ["App", "Queue"]);
    assert.ok(await area() < originalArea, "Hiding the S3 service must reclaim the unused space");
    await page.keyboard.press("Escape");
    await mode.selectOption("1");
    await depth.selectOption("3");
    await waitCount(cards(), 2);
    assert.equal(await depth.inputValue(), "3");
    assert.equal(await mode.inputValue(), "1");
    assert.equal(await label("作成依存を表示").count(), 0);
    await filter().click();
    await button("リソース名", hiddenChoices).click();
    await query.fill("BucketPolicy");
    assert.equal(await hiddenChoices.locator(".choice-items input").count(), 0);
    await query.fill("Lambda");
    await button("全選択", hiddenChoices).click();
    await waitCount(cards(), 1);
    await page.keyboard.press("Escape");
    await depth.selectOption("1");
    await waitCount(cards(), 2);
    await cards().filter({ hasText: "× 1" }).first().waitFor();
    await mode.selectOption("2");
    await waitCount(cards(), 0);
    await mode.selectOption("0");
    assert.equal(await depth.inputValue(), "1");
    await depth.selectOption("4");
    await waitCount(cards(), 1);
    await button("S3 の非表示を解除").click();
    await waitCount(cards(), 3);
    await button("すべて再表示").click();
    await waitCount(cards(), 4);
    assert.deepEqual(await geometry(), original);
    await filter().click();
    await button("全選択", hiddenChoices).click();
    await waitCount(cards(), 0);
    await page.getByText(/この図のカードはすべて非表示/).waitFor();
    await page.keyboard.press("Escape");
    await button("すべて再表示").click();
    await waitCount(cards(), 4);
    assert.deepEqual(await geometry(), original);
    await cards().first().click();
    await button("このカードを一時的に隠す").click();
    await waitCount(cards(), 3);
    await button("リソース一覧").click();
    await waitCount(listRows, 4);
    await button("構成図").click();
    await waitCount(cards(), 3);
    await button("すべて再表示").click();
    await waitCount(cards(), 4);
    assert.deepEqual(await geometry(), original);
    console.log(
      "temporary hide: names, services, compact layout, level and mode switches, restore and independent list OK",
    );
    await cards().nth(0).click();
    await cards()
      .nth(1)
      .click({ modifiers: ["Control"] });
    await page.locator(".edits>summary").click();
    await Promise.all([waitSave(), button("まとめて非表示").click()]);
    await waitCount(cards(), 2);
    // The list may still show hidden cards. Shared JSON/HTML must be exported
    // from the diagram, not the list's scope or an unrelated tab's view.
    const output = page.locator(".download");
    const openOutput = async () => {
      if ((await output.getAttribute("open")) === null)
        await output.locator(":scope > summary").click();
    };
    for (const tab of ["リソース一覧", "診断"]) {
      await button(tab).click();
      if (tab === "リソース一覧") {
        await label("名前・種類で検索").fill("Lambda");
        await waitCount(page.locator(".resource-table tbody tr"), 1);
      }
      await openOutput();
      await label("出力範囲").selectOption("team");
      assert.equal(await button("JSON", output).count(), 0);
      assert.equal(await button("HTML", output).count(), 0);
      if (tab === "リソース一覧") {
        await button("Excel", output).waitFor();
        const list = JSON.parse(
          await output.locator("pre").first().textContent(),
        );
        assert.deepEqual(
          list.nodes.map((n) => n.name),
          ["App"],
        );
      }
      await button("構成図で共有範囲を確認", output).click();
      await waitCount(cards(), 2);
      await openOutput();
      await button("JSON", output).waitFor();
      await button("HTML", output).waitFor();
      const shared = JSON.parse(
        await output.locator("pre").first().textContent(),
      );
      assert.equal(shared.nodes.length, 2);
      await output.locator(":scope > summary").click();
    }
    console.log(
      "shared JSON and HTML require the diagram, Excel keeps list filters",
    );
    await page.close();
    await open("/p/alpha/");
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 2);
    // A default view with all remaining cards hidden must not lock the user out of named views.
    const editedPage = page;
    await editedPage.locator(".canvas g[data-index]").first().click();
    await editedPage
      .locator(".canvas g[data-index]")
      .last()
      .click({ modifiers: ["Control"] });
    await editedPage.locator(".edits>summary").click();
    await Promise.all([waitSave(), button("まとめて非表示").click()]);
    await waitCount(cards(), 0);
    await button("図を調整").click();
    await label("表示する図").selectOption({ label: "移行説明" });
    await waitCount(
      editedPage.locator('.diagram-workspace g[aria-label="業務の入口"]'),
      1,
    );
    await button("閉じる", editedPage.locator(".diagram-workspace")).click();
    await button("プロジェクト").click();
    await row("alpha").getByText("解析済み", { exact: true }).waitFor();
    await checkGuide(page.locator("dialog.project-screen"));
    console.log("server re-open, dashboard and guide in new tabs ok");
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
    await button("今回だけローカル解析").click();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    assert.equal(await button("AWS 照合").count(), 0);
    assert.equal(
      await page.getByRole("link", { name: "AWS コンソールで開く" }).count(),
      0,
    );
    await button(/解析を実行/)
      .first()
      .click();
    await label("解析履歴")
      .locator("option")
      .nth(1)
      .waitFor({ state: "attached" });
    await checkVerification();
    console.log(
      "mocked AWS default, explicit local run, repeat verification and link isolation ok",
    );
    // A previous run or a delayed comparison is not a successful empty diff.
    const hold = Promise.withResolvers();
    await page.route(
      "**/api/diff/*/*",
      async (r) => {
        await hold.promise;
        await r.abort();
      },
      { times: 1 },
    );
    await button("履歴比較").click();
    const compared = page.getByLabel("比較元", { exact: false });
    const betaHistory = label("解析履歴");
    const firstBeta = await betaHistory
      .locator("option")
      .last()
      .getAttribute("value");
    assert.notEqual(firstBeta, "1");
    assert.deepEqual(
      (await betaHistory.locator("option").allTextContents()).map(
        (t) => t.trim().split(/\s/)[0],
      ),
      ["#2", "#1"],
    );
    await compared.selectOption(firstBeta);
    assert.match(
      await compared.locator("option:checked").textContent(),
      /^#1\s/,
    );
    await page.getByText("履歴を比較中…").waitFor();
    assert.equal(
      await page.getByText(/比較対象の構成に変更はありません/).count(),
      0,
    );
    hold.resolve();
    await button("比較を再試行").click();
    await page.getByText("履歴を比較中…").waitFor({ state: "detached" });
    assert.equal(await button("比較を再試行").count(), 0);
    await compared.selectOption(await label("解析履歴").inputValue());
    await page.getByText(/別の解析履歴を選択/).waitFor();
    await button("構成図").click();
    await checkOperations();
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
    await page.route("**/api/projects", (r) => r.abort(), { times: 1 });
    await button("プロジェクトを削除").click();
    await page.getByText(/一覧の再取得に失敗しました/).waitFor();
    await row("beta").waitFor({ state: "detached" });
    await button("一覧を再読み込み").click();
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
    console.error(e.stack?.slice(0, 620), errors);

    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
