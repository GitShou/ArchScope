const { chromium } = require("playwright");
const assert = require("node:assert/strict");
assert.match(process.argv[2], /^\d{1,5}$/);
const root = "http://127.0.0.1:" + process.argv[2];
(async () => {
  const browser = await chromium.launch({ channel: "msedge" });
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
    await button("保存して開く").click();
    await responseReady.promise;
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
    await first().click();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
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
    await page.route("**/api/jobs", (r) => r.fulfill({ json: running }), {
      times: 1,
    });
    await page.route("**/api/jobs/synthetic", (r) =>
      r.fulfill({ json: jobState }),
    );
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
      { times: 2 },
    );
    await page.reload();
    await button("中断").click();
    const history = label("解析履歴");
    await history.locator("option").nth(1).waitFor({ state: "attached" });
    assert.equal(await history.inputValue(), "1");
    await page.route("**/api/jobs", (r) => r.abort(), { times: 1 });
    await page.reload();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    await page.getByText(/解析ジョブの状態を取得できません/).waitFor();
    await page.reload();
    await label("構成図の詳細度").selectOption("4");
    await waitCount(cards(), 4);
    console.log(
      "scoped interruption, partial history and persistent job warning ok",
    );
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
    await button("図を調整").click();
    await copyDiagram(forbidden[0]);
    await work.locator(".canvas g[data-index]").first().click();
    await work.getByText("役割名と配置の履歴", { exact: true }).click();
    await label("この図での役割名").fill(forbidden[1]);
    await adjust("役割名を保存").click();
    await waitCount(work.locator('g[aria-label="PRIVATE_ROLE_MARKER"]'), 1);
    await chooseDiagram.selectOption("work");
    await waitCount(work.locator(".canvas g[data-index]"), 4);
    await adjust("全選択").click();
    await label("新しいグループ名").fill(forbidden[2]);
    await adjust("グループ化").click();
    await adjust("案を破棄").click();
    await adjust("閉じる").click();
    await page.locator(".download > summary").click();
    for (const mode of ["team", "external", "public"]) {
      await label("出力範囲").selectOption(mode);
      for (const format of ["JSON", "HTML"]) {
        const [file] = await Promise.all([
          page.waitForEvent("download"),
          button(format).click(),
        ]);
        const body = require("node:fs").readFileSync(await file.path(), "utf8");
        assert.ok(body.length);
        inspect(body);
      }
    }
    await page.locator(".download > summary").click();
    console.log(
      "private diagram, role and discarded draft excluded from shared JSON/HTML",
    );
    await label("構成図の詳細度").selectOption("2");
    await button("図を調整").click();
    await adjust("全選択").click();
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
    await button("図を調整").click();
    await copyDiagram("移行説明", "解析 #1 ・ 移行説明");
    await waitCount(roleCard, 1);
    await copyDiagram("障害調査", "解析 #1 ・ 障害調査");
    await waitCount(work.locator('g[aria-label="監視対象"]'), 1);
    await adjust("閉じる").click();
    console.log(
      "two named diagrams and roles isolated after reload and reanalysis",
    );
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
    console.error(e.stack?.slice(0, 620), errors);

    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
