// Optional Edge regression. The viewer, history and all HTTP requests are local fixtures.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const {
  button,
  card,
  errors,
  graph,
  runs,
  screen,
  view_key,
} = require("./editBrowser.cjs");

const missing = {
  code: "IAC_FILE_SKIPPED",
  repository: "main",
  severity: "warning",
  scope: "infra/unreadable.tf",
  reason: "encoding",
};
const reference = {
  code: "CFN_DYNAMIC_UNRESOLVED",
  severity: "warning",
  repository: "main",
  scope: "one",
  source: { template: "main/bucket.yaml", line: 17 },
  count: 2,
};
const unsupported = {
  code: "UNSUPPORTED_RESOURCE_TYPE",
  severity: "info",
  repository: "other",
  entity_id: "four",
};
const previous = {
  ...graph,
  diagnostics: [
    { ...reference, source: { ...reference.source, line: 8 } },
    { code: "TF_EXPRESSION_UNRESOLVED", severity: "info", scope: "two" },
  ],
};

async function open(
  browser,
  diagnostics,
  partial = false,
  earlier,
  base = graph,
) {
  const history = earlier ? [{ ...runs[0], id: 3 }, ...runs] : runs;
  const result = {
    ...base,
    metadata: {
      partial,
      repositories: ["main", "other"],
      iac_coverage: [
        {
          repository: "main",
          mode: "auto",
          roots: 1,
          analyzed: 1,
          skipped: 0,
          excluded_files: diagnostics.includes(missing) ? 1 : 0,
        },
      ],
    },
    diagnostics,
  };
  const page = await screen(browser, false, result, (route) => {
    const req = route.request();
    assert.equal(req.method(), "GET");
    const path = new URL(req.url()).pathname;
    if (path.endsWith("/api/runs")) {
      return route.fulfill({
        json: {
          view_key,
          repo: "demo",
          runs: [
            { ...history[0], partial: Number(partial) },
            ...history.slice(1),
          ],
        },
      });
    }
    if (path.endsWith("/api/runs/" + history[1].id))
      return route.fulfill({ json: previous });
    if (earlier && path.endsWith("/api/runs/1"))
      return route.fulfill({ json: earlier });
    if (path.endsWith("/api/runs/" + history[0].id))
      return route.fulfill({ json: result });
    return route.fallback();
  });
  await card(page, "one").waitFor();
  return page;
}

const diagnosticTab = (page) =>
  page.locator("nav").getByRole("button", { name: /^診断/ });
const rows = (page) => page.locator(".dx-row");
const detail = (page) =>
  page.getByRole("complementary", { name: "診断の詳細" });
const investigate = (page) => button(detail(page), "AI 調査の対象に指定");

async function partialRun(browser) {
  // Source order deliberately differs from severity order.
  const page = await open(browser, [unsupported, reference, missing], true);
  await page.getByLabel("リポジトリ", { exact: true }).selectOption("other");
  await card(page, "one").waitFor({ state: "detached" });
  await button(page, "部分解析の通知を閉じる").click();
  await diagnosticTab(page).click();
  await page.getByRole("heading", { name: "部分解析" }).waitFor();
  await page.getByText(/不在や削除は判断できません/).waitFor();
  assert.equal(await button(page, "部分解析の通知を閉じる").count(), 0);
  assert.deepEqual(await rows(page).locator(".dx-badge").allInnerTexts(), [
    "重要",
    "警告",
    "情報",
  ]);
  assert.equal(await rows(page).first().getAttribute("aria-pressed"), "true");
  assert.match(await detail(page).innerText(), /infra\/unreadable\.tf/);
  assert.equal(await button(detail(page), "構成図で表示").count(), 0);
  assert.equal(await investigate(page).count(), 0);

  // An issue in another repository must open the right node even when the
  // diagram was showing a different repository before switching tabs.
  const linked = rows(page).filter({ hasText: "動的参照" });
  await linked.click();
  assert.match(await detail(page).innerText(), /main\/bucket\.yaml.*17/);
  assert.match(await linked.innerText(), /×\s*2/);
  await button(detail(page), "構成図で表示").click();
  await card(page, "one").waitFor();
  assert.equal(await card(page, "one").getAttribute("aria-pressed"), "true");
  await diagnosticTab(page).click();
  await rows(page).filter({ hasText: "four" }).click();
  await button(detail(page), "リソース詳細").click();
  await page
    .getByRole("complementary")
    .getByRole("heading", { name: "four", exact: true })
    .waitFor();
  assert.equal(
    await page
      .getByRole("row")
      .filter({ hasText: "four" })
      .getByRole("button")
      .getAttribute("aria-current"),
    "true",
  );
  await page.close();
  console.log(
    "Diagnostics: partial warning, severity and navigation across repositories passed",
  );
}

async function emptyPartialRun(browser) {
  const page = await open(browser, [], true);
  await button(page, "部分解析の通知を閉じる").click();
  await diagnosticTab(page).click();
  await page.getByText(/0件です。未解析の範囲があります/).waitFor();
  assert.equal(await rows(page).count(), 0);
  assert.equal(await detail(page).count(), 0);
  // Older findings missing from an incomplete run are not resolved.
  const toolbar = page.locator(".dx-toolbar");
  await toolbar.getByLabel("比較元", { exact: true }).selectOption("1");
  await toolbar.getByLabel("変化", { exact: true }).selectOption("未確認");
  await rows(page).nth(1).waitFor();
  assert.equal(await rows(page).count(), 2);
  await page.close();
  console.log(
    "Diagnostics: zero findings in an incomplete run remains distinct",
  );
}

async function filtersAndComparison(browser) {
  const recent = {
    code: "TF_VARS_SKIPPED",
    severity: "warning",
    repository: "main",
  };
  const page = await open(browser, [unsupported, reference, recent], false, {
    ...graph,
    diagnostics: [unsupported],
  });
  const baselineRequests = [];
  page.on("request", (req) => {
    const match = new URL(req.url()).pathname.match(/\/api\/runs\/([12])$/);
    if (match) baselineRequests.push(match[1]);
  });
  await page.getByLabel("リポジトリ", { exact: true }).selectOption("other");
  await diagnosticTab(page).click();
  const toolbar = page.locator(".dx-toolbar");
  const field = (label) => toolbar.getByLabel(label, { exact: true });
  const search = field("診断を検索");
  const severity = field("重要度");
  const repository = field("リポジトリ");
  const baseline = field("比較元");
  const change = field("変化");
  const list = rows(page);
  await search.waitFor();
  assert.equal(await list.count(), 3);
  await search.fill("bucket.yaml");
  assert.equal(await list.count(), 1);
  assert.match(await list.innerText(), /動的参照/);
  await search.fill("no-matching-issue");
  assert.equal(await list.count(), 0);
  assert.equal(await detail(page).count(), 0);
  await search.fill("");
  await severity.selectOption("情報");
  assert.equal(await list.count(), 1);
  assert.match(await list.innerText(), /four/);
  await repository.selectOption("main");
  assert.equal(await list.count(), 0);
  await severity.selectOption("");
  assert.equal(await list.count(), 2);
  await repository.selectOption("");
  assert.equal(await list.count(), 3);
  await field("まとめ方").selectOption("service");
  await button(toolbar, "条件をクリア").click();
  assert.equal(await field("まとめ方").inputValue(), "");

  // Comparing is opt-in. Only the source line changed for the dynamic
  // reference, so it must stay in the continuing set.
  assert.equal(baselineRequests.length, 0);
  await baseline.selectOption("2");
  await change.selectOption("継続");
  assert.equal(await list.count(), 1);
  assert.match(await list.innerText(), /動的参照/);
  await page.getByRole("button", { name: /^新規\s*1$/ }).click();
  assert.equal(await change.inputValue(), "新規");
  assert.equal(await list.count(), 1);
  assert.match(await list.innerText(), /変数ファイル/);
  await change.selectOption("再発");
  assert.equal(await list.count(), 1);
  assert.match(await list.innerText(), /four/);
  await change.selectOption("解消");
  assert.equal(await list.count(), 1);
  assert.match(await list.innerText(), /Terraform/);
  assert.equal(await button(detail(page), "構成図で表示").count(), 0);
  assert.equal(await button(detail(page), "リソース詳細").count(), 0);
  assert.equal(await investigate(page).count(), 0);
  // The zero-count button and the dropdown must agree even when no
  // underlying row contributes that option.
  await page.getByRole("button", { name: /^未確認\s*0$/ }).click();
  assert.equal(await change.inputValue(), "未確認");
  assert.equal(await list.count(), 0);
  assert.deepEqual(baselineRequests.sort(), ["1", "2"]);
  await baseline.selectOption("0");
  assert.equal(await change.count(), 0);
  assert.equal(await list.count(), 3);
  await page.close();
  console.log(
    "Diagnostics: search, independent filters and explicit comparison passed",
  );
}

async function investigationPreview(browser) {
  const source = {
    ...graph.nodes.one,
    type: "CI::Code::Source",
    id: "source",
    logical_id: "source",
  };
  const page = await open(
    browser,
    [reference, { code: "AI_CONFLICT", entity_id: "source" }],
    false,
    undefined,
    { ...graph, nodes: { ...graph.nodes, source } },
  );
  const api = (path) => new URL("api/" + path, page.url()).href;
  const previews = [],
    jobs = [];
  await page.route(api("defaults"), (route) =>
    route.fulfill({
      json: {
        environment: "unified",
        providers: ["mock"],
        settings_revision: "a".repeat(64),
        region: "",
        model: "",
        endpoint: "",
        snapshot: false,
      },
    }),
  );
  // First the target is gone, then there is only an unrelated candidate.
  // Subsequent previews contain a matching and an unrelated action.
  await page.route(api("preview"), (route) => {
    previews.push(route.request().postDataJSON());
    const nodes = { two: "two" };
    if (previews.length > 1) nodes.one = "one";
    const plan = (previews.length > 2 ? ["two", "one"] : ["two"]).map(
      (to, i) => ({
        id: "e" + i,
        from: i ? "source" : "other-source",
        to,
        action: "inspect_source",
        status: "planned",
        sites: [],
      }),
    );
    return route.fulfill({
      json: {
        preview_digest: "b".repeat(64),
        intent: ["code"],
        diagnostics: 1,
        nodes,
        stacks: [],
        endpoint: null,
        requests: plan.map(({ id }) => ({ evidence_ids: [id] })),
        investigation: { plan },
      },
    });
  });
  await page.route(api("jobs"), (route) => {
    if (route.request().method() === "GET") return route.fallback();
    jobs.push(route.request().postDataJSON());
    return route.fulfill({ json: { job: "mock-job" } });
  });
  await page.route(api("jobs/mock-job"), (route) =>
    route.fulfill({ json: { job: "mock-job", status: "cancelled" } }),
  );

  await diagnosticTab(page).click();
  await investigate(page).click();
  const dialog = page.getByRole("dialog");
  const preview = button(dialog, "プレビュー（通信なし）");
  const start = button(dialog, "モック で実行");
  await dialog.getByText(/診断からの調査対象.*one/).waitFor();
  await preview.click();
  await dialog.getByRole("alert").waitFor();
  assert.equal(previews.length, 0);
  assert.equal(await start.count(), 0);
  await dialog.getByLabel("AIプロバイダー").selectOption("mock");
  await dialog.getByLabel("今回の実行で AI を使う").check();
  await preview.click();
  await dialog.getByRole("alert").waitFor();
  assert.equal(previews.length, 0);
  await dialog.getByLabel("自律調査（単一対象）").check();
  await preview.click();
  await dialog.getByText(/この診断の対象を調査できません/).waitFor();
  assert.equal(await start.count(), 0);
  await preview.click();
  await dialog.getByText(/候補がないため推論しません/).waitFor();
  assert.equal(await start.count(), 0);
  await preview.click();
  await start.waitFor();
  const focus = dialog.getByRole("combobox", { name: /^調査対象/ });
  assert.equal(await focus.inputValue(), "one");
  assert.equal(await focus.isDisabled(), true);
  const payload = await dialog.locator("pre").textContent();
  assert.deepEqual(JSON.parse(payload), [{ evidence_ids: ["e1"] }]);
  assert.equal(previews.length, 3);
  assert.ok(
    previews.every(
      (p) => p.provider === "mock" && p.investigation && p.ai && !p.focus,
    ),
  );
  assert.deepEqual(jobs, []);
  await button(dialog, "閉じる").click();
  // A code source is not in the AWS mapping list but is a valid endpoint
  // of a planned action. Closing the first preview must drop its focus.
  await rows(page).filter({ hasText: "source" }).click();
  await investigate(page).click();
  await dialog.getByText(/診断からの調査対象.*source/).waitFor();
  await preview.click();
  await start.waitFor();
  assert.equal(await focus.inputValue(), "source");
  assert.equal(await focus.isDisabled(), true);
  assert.deepEqual(JSON.parse(await dialog.locator("pre").textContent()), [
    { evidence_ids: ["e1"] },
  ]);
  assert.equal(previews.length, 4);
  assert.deepEqual(jobs, []);
  await start.click();
  await dialog.waitFor({ state: "hidden" });
  assert.equal(jobs.length, 1);
  assert.equal(jobs[0].focus, "source");
  assert.equal(jobs[0].preview_digest, "b".repeat(64));
  assert.equal(jobs[0].provider, "mock");
  await page.close();
  console.log(
    "Diagnostics: preview and explicit mock investigation stay scoped to one node",
  );
}

async function main() {
  const browser = await chromium.launch({
    channel: process.env.UI_BROWSER || "msedge",
    headless: true,
    args: ["--disable-background-networking", "--disable-component-update"],
  });
  try {
    await partialRun(browser);
    await emptyPartialRun(browser);
    await filtersAndComparison(browser);
    await investigationPreview(browser);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
