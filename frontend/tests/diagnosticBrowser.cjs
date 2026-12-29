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
  metadata: { tf_vars_checked: { "test-stack": ["terraform.tfvars"] } },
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
    scope: "test-stack",
    file: "terraform.tfvars",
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

async function diagnosticEvidence(browser) {
  const kind = graph.nodes.one.type;
  const target = "111111111111/ap-northeast-1";
  const page = await open(
    browser,
    [
      {
        code: "REFERENCE_UNRESOLVED",
        entity_id: "one",
        ref_ids: ["ref", "safe"],
        path: "/tag",
      },
      { code: "AWS_COVERAGE_MISSING", kind: "AWS::SQS::Queue", target },
      { code: "AWS_MATCH_UNKNOWN", kind, target },
      { code: "INCOMPLETE", kind, target, reason: "permission_denied" },
      { code: "INCOMPLETE", kind, target, reason: "throttled" },
      { code: "INCOMPLETE", kind, target, reason: "partial" },
      { code: "APPLICATION_INCOMPLETE", scope: "main", repository: "main" },
    ],
    false,
    undefined,
    {
      ...graph,
      inventory: {
        account: "111111111111",
        region: "ap-northeast-1",
        coverage: { [kind]: "complete", "stack:hidden": "complete" },
        items: [],
        failures: [
          { type: kind, api: "GetBucketPolicy", reason: "permission_denied" },
          { type: kind, api: "GetBucketTagging", reason: "throttled" },
        ],
      },
      references: {
        ref: {
          source_entity: "one",
          path: "/tag",
          status: "ambiguous",
          kind: "REF",
          direct_target: "TargetName",
          resolved_target_ids: ["two", "three"],
        },
        safe: {
          source_entity: "one",
          path: "/tag",
          status: "unresolved",
          kind: "IMPORT_VALUE",
          direct_target: "NotALogicalId",
          resolved_target_ids: [],
        },
      },
      evidence: {
        affected: { reference_ids: ["ref"] },
      },
      edges: [
        {
          source_id: "one",
          target_id: "two",
          status: "conditional",
          kind: "ASSOCIATION",
          evidence_ids: ["affected"],
        },
        {
          source_id: "one",
          target_id: "three",
          status: "inactive",
          kind: "ASSOCIATION",
          reference: "ref",
        },
        {
          source_id: "one",
          target_id: "four",
          status: "confirmed",
          kind: "ASSOCIATION",
        },
      ],
      application: {
        version: 1,
        flows: [],
        technologies: [],
        repositories: [
          {
            id: "main",
            technologies: [],
            no_connections: 0,
            languages: [
              {
                language: "Other",
                total: 5,
                analyzed: 0,
                unsupported: 3,
                failed: 1,
                excluded: 1,
              },
            ],
            issues: [
              {
                file: "legacy.rs",
                reason: "未対応の言語・拡張子",
                category: "unsupported",
              },
              {
                file: "broken.ts",
                reason: "読み込み・構文解析に失敗",
                category: "failed",
              },
              {
                file: "test.ts",
                reason: "テスト・Storybook・型定義",
                category: "excluded",
              },
            ],
            issue_counts: { unsupported: 3, failed: 1, excluded: 1 },
          },
        ],
      },
    },
  );
  await diagnosticTab(page).click();
  const search = page.getByLabel("診断を検索");
  const panel = detail(page);
  await search.fill("REFERENCE_UNRESOLVED");
  assert.match(await panel.innerText(), /TargetName/);
  assert.doesNotMatch(await panel.innerText(), /NotALogicalId/);
  assert.match(await panel.innerText(), /2 本（うち条件付き 1 本）/);
  assert.match(await panel.innerText(), /main \/ one → main \/ two/);
  assert.doesNotMatch(
    await panel.innerText(),
    /→ main \/ three|→ other \/ four/,
  );
  await search.fill("AWS_COVERAGE_MISSING");
  assert.match(await panel.innerText(), /取得記録なし/);
  await search.fill("AWS_MATCH_UNKNOWN");
  assert.match(await panel.innerText(), /取得完了 ・ 0 件/);
  assert.doesNotMatch(
    await panel.innerText(),
    /GetBucketPolicy|GetBucketTagging/,
  );
  await search.fill("permission_denied");
  assert.match(await panel.innerText(), /GetBucketPolicy/);
  assert.doesNotMatch(await panel.innerText(), /GetBucketTagging/);
  await search.fill("throttled");
  assert.match(await panel.innerText(), /GetBucketTagging/);
  assert.doesNotMatch(await panel.innerText(), /GetBucketPolicy/);
  await search.fill("partial");
  assert.match(await panel.innerText(), /対応は未確認/);
  assert.doesNotMatch(
    await panel.innerText(),
    /GetBucketPolicy|GetBucketTagging/,
  );
  const aws = page
    .locator(".dx-overview > details")
    .filter({ hasText: "AWS 照合" });
  await aws.locator(":scope > summary").click();
  await aws.getByText(/取得済みの種別と件数/).click();
  assert.match(await aws.innerText(), /AWS::S3::Bucket ・ 0 件/);
  assert.doesNotMatch(await aws.innerText(), /hidden/);
  await search.fill("legacy.rs");
  assert.equal(await rows(page).count(), 1);
  await panel.getByText("ソースの指摘箇所").click();
  assert.match(await panel.innerText(), /legacy.rs/);
  assert.match(await panel.innerText(), /2 件はファイルの記録を省略/);
  assert.doesNotMatch(await panel.innerText(), /broken.ts|test.ts/);
  await search.fill("broken.ts");
  await panel.getByText("ソースの指摘箇所").click();
  assert.match(await panel.innerText(), /broken.ts/);
  assert.doesNotMatch(await panel.innerText(), /legacy.rs|test.ts/);
  await search.fill("REFERENCE_UNRESOLVED");
  await button(panel, "main / two").click();
  await card(page, "two").waitFor();
  assert.equal(await card(page, "two").getAttribute("aria-pressed"), "true");
  await page.close();
  console.log(
    "Diagnostics: affected references, AWS collection and issue-specific files passed",
  );
}

async function returnToDiagnostics(browser) {
  const many = Array.from({ length: 75 }, (_, i) => ({
    ...reference,
    count: 1,
    source: {
      template: (i % 2 ? "west" : "east") + "/trace" + i + ".yaml",
      line: i + 1,
    },
  }));
  const page = await open(browser, [
    ...many,
    { ...unsupported, file: "other.yaml" },
  ]);
  await diagnosticTab(page).click();
  const field = (label) =>
    page.locator(".dx-toolbar").getByLabel(label, { exact: true });
  const search = field("診断を検索");
  const picked = page.locator('.dx-row[aria-pressed="true"]');
  const top = () =>
    page.locator(".dx-results").evaluate((list) => list.scrollTop);
  await field("比較元").selectOption("1");
  await field("変化").waitFor();
  await search.fill("yaml");
  await field("まとめ方").selectOption("cause");
  await button(page, "さらに表示").click();
  const others = page
    .locator(".dx-group")
    .filter({ hasText: "関係解析の対象外" });
  await others.click();
  assert.doesNotMatch(
    (await page.locator(".dx-group").allInnerTexts()).join(" "),
    /CFN_DYNAMIC_UNRESOLVED|UNSUPPORTED_RESOURCE_TYPE/,
  );
  await rows(page).filter({ hasText: "trace66.yaml" }).click();
  const before = await top();
  assert.ok(before > 1000);
  await button(detail(page), "構成図で表示").click();
  await card(page, "one").waitFor();
  await diagnosticTab(page).click();
  await picked.filter({ hasText: "trace66.yaml" }).waitFor();
  assert.equal(await field("比較元").inputValue(), "1");
  assert.equal(await field("まとめ方").inputValue(), "cause");
  assert.equal(await search.inputValue(), "yaml");
  assert.equal(await others.getAttribute("aria-expanded"), "false");
  assert.equal(await top(), before);
  await search.fill("east");
  assert.equal(await rows(page).count(), 38);
  assert.equal(await top(), 0);
  assert.match(await picked.innerText(), /trace0\.yaml/);
  assert.match(await detail(page).innerText(), /trace0\.yaml/);
  assert.match(await page.locator(".dx-stats").innerText(), /全 76 件/);
  assert.match(
    await page.locator(".dx-count").innerText(),
    /38 \/ 78 件.*比較元/,
  );
  const history = page.getByLabel("解析履歴", { exact: true });
  await history.selectOption("1");
  await rows(page).filter({ hasText: "bucket.yaml" }).waitFor();
  assert.equal(await search.inputValue(), "");
  assert.equal(await field("まとめ方").inputValue(), "");
  await search.fill("terraform");
  await history.selectOption("2");
  await picked.filter({ hasText: "trace0.yaml" }).waitFor();
  assert.equal(await search.inputValue(), "east");
  assert.equal(await field("比較元").inputValue(), "1");
  await page.close();
  console.log(
    "Diagnostics: per-run selection, comparison, groups and list position restored",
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

const primary = {
  account: "111111111111",
  region: "ap-northeast-1",
  profile: "demo",
};
const additional = {
  account: "222222222222",
  region: "us-west-2",
  profile: "other",
};
async function fillTarget(form, target) {
  await form.getByLabel("アカウント ID").fill(target.account);
  await form.getByLabel("リージョン").fill(target.region);
  await form.getByLabel("AWS プロファイル").fill(target.profile);
}

async function checkAwsConnections(browser) {
  const page = await screen(browser, false);
  const api = (path) => new URL("api/" + path, page.url()).href;
  const check = (form) => button(form, "AWS 接続を確認");
  const calls = [];
  const login = Promise.withResolvers();
  const late = Promise.withResolvers();
  const handler = async (route) => {
    assert.equal(route.request().method(), "POST");
    calls.push(route.request().postDataJSON());
    const id = calls.length;
    if (id === 1) await login.promise;
    if (id === 2)
      return route.fulfill({
        status: 422,
        json: { detail: "別のアカウントです" },
      });
    if (id === 3) await late.promise;
    return route.fulfill({
      json: {
        message:
          id === 1 ? "SSO ログインが完了しました。" : "接続を確認しました。",
        renewed: id === 1,
      },
    });
  };
  await page.route(api("aws/profile-check"), handler);
  await page.route(api("defaults"), (route) =>
    route.fulfill({
      json: {
        environment: "unified",
        providers: ["mock"],
        settings_revision: "e".repeat(64),
        region: primary.region,
        model: "",
        endpoint: "",
        snapshot: false,
        saved: { ...primary, verify_on_run: true },
      },
    }),
  );
  await button(page, "AWS・AI 設定").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("取得方法").selectOption("verify");
  const first = dialog.locator(".primary-aws");
  const second = dialog.locator("section.target");
  await button(dialog, "＋ AWS 対象を追加").click();
  await fillTarget(second, additional);
  assert.deepEqual(calls, []);
  await check(first).click();
  const cancel = button(dialog, "接続確認を中断");
  await cancel.waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await button(dialog, "設定を保存").isDisabled(), true);
  assert.equal(await check(second).isDisabled(), true);
  assert.equal(await second.getByLabel("リージョン").isDisabled(), true);
  login.resolve();
  await first.getByText("SSO ログインが完了しました。").waitFor();
  await first.getByLabel("AWS プロファイル").fill("changed");
  assert.equal(await first.getByRole("status").count(), 0);
  await check(second).click();
  await second.getByText("別のアカウントです").waitFor();
  assert.equal(await first.getByRole("alert").count(), 0);
  await Promise.all([
    page.waitForRequest(api("aws/profile-check")),
    check(second).click(),
  ]);
  await cancel.click();
  await second.getByText("AWS の接続確認を中断しました。").waitFor();
  late.resolve();
  await second.getByLabel("リージョン").fill("us-east-1");
  assert.equal(await second.getByRole("status").count(), 0);
  assert.deepEqual(calls, [primary, additional, additional]);
  await button(dialog, "閉じる").click();

  // Registration is also available before the first project exists.
  await openRegistration(page, handler);
  const form = page.locator(".primary-aws");
  await form.getByLabel("解析時に AWS と照合する").check();
  await check(form).click();
  await form.getByRole("alert").waitFor();
  assert.equal(calls.length, 3);
  await fillTarget(form, primary);
  await check(form).click();
  await form.getByText("接続を確認しました。").waitFor();
  assert.deepEqual(calls, [primary, additional, additional, primary]);
  await page.close();
  console.log(
    "AWS: manual checks stay scoped to the project, target and request",
  );
}

async function openRegistration(page, handler, projects = []) {
  const root = new URL("/", page.url()).href;
  await page.route(root, (route) =>
    route.fulfill({
      contentType: "text/html; charset=utf-8",
      body: '<!doctype html><meta charset="UTF-8"><meta name="session" content="test"><link rel="stylesheet" href="/app.css"><div id="root" data-launcher="1"></div><script src="/app.js"></script>',
    }),
  );
  await page.route(root + "api/projects", (route) => {
    if (route.request().method() === "POST") {
      projects.push(route.request().postDataJSON());
      return route.fulfill({ json: { saved: true } });
    }
    return route.fulfill({
      json: {
        workspace: "demo",
        projects: [],
        launcher: true,
        picker: false,
        gitlab: false,
      },
    });
  });
  await page.route(root + "api/aws/profile-check", handler);
  await page.goto(root);
}

async function saveAwsConnections(browser) {
  const page = await screen(browser, false);
  const home = page.url();
  const checks = [],
    settings = [],
    projects = [];
  const rejected = { ...additional, profile: "expired" };
  const handler = (route) => {
    assert.equal(route.request().method(), "POST");
    const destination = route.request().postDataJSON();
    checks.push(destination);
    return destination.profile === rejected.profile
      ? route.fulfill({
          status: 422,
          json: { detail: "認証先の確認に失敗しました" },
        })
      : route.fulfill({
          json: { renewed: false, message: "接続を確認しました。" },
        });
  };
  await page.route(home + "api/aws/profile-check", handler);
  await page.route(home + "api/defaults", (route) =>
    route.fulfill({
      json: {
        environment: "unified",
        providers: ["mock"],
        settings_revision: "e".repeat(64),
        region: primary.region,
        model: "",
        endpoint: "",
        snapshot: false,
      },
    }),
  );
  await page.route(home + "api/preferences?revision=*", (route) => {
    assert.equal(route.request().method(), "PUT");
    settings.push(route.request().postDataJSON());
    return route.fulfill({
      json: {
        saved: true,
        active_aws: null,
        settings_revision: String(settings.length).repeat(64),
      },
    });
  });
  await button(page, "AWS・AI 設定").click();
  const dialog = page.getByRole("dialog");
  const save = button(dialog, "設定を保存");
  const saved = dialog.getByText(/設定を保存しました/);
  await save.click();
  await saved.waitFor();
  assert.equal(settings.length, 1);
  assert.deepEqual(checks, []);

  // Never write a partially verified list. Keep both fields editable after failure.
  await dialog.getByLabel("取得方法").selectOption("verify");
  const first = dialog.locator(".primary-aws");
  const second = dialog.locator("section.target");
  await fillTarget(first, primary);
  await button(dialog, "＋ AWS 対象を追加").click();
  await fillTarget(second, rejected);
  await save.click();
  await dialog
    .getByText(/認証先の確認に失敗しました/)
    .first()
    .waitFor();
  assert.deepEqual(checks, [primary, rejected]);
  assert.equal(settings.length, 1);
  assert.equal(
    await first.getByLabel("アカウント ID").inputValue(),
    primary.account,
  );
  assert.equal(
    await second.getByLabel("AWS プロファイル").inputValue(),
    rejected.profile,
  );
  await second.getByLabel("AWS プロファイル").fill(additional.profile);
  await save.click();
  await saved.waitFor();
  assert.deepEqual(checks.at(-1), additional);
  assert.equal(settings.length, 2);
  assert.equal(settings[1].profile, primary.profile);
  assert.equal(settings[1].additional[0].profile, additional.profile);
  await first.getByLabel("AWS プロファイル").fill(rejected.profile);
  await save.click();
  await dialog
    .getByText(/認証先の確認に失敗しました/)
    .first()
    .waitFor();
  assert.deepEqual(checks.at(-1), { ...primary, profile: rejected.profile });
  assert.equal(settings.length, 2);
  await button(dialog, "閉じる").click();

  // Saving the very first project runs without any saved project context.
  checks.length = 0;
  await openRegistration(page, handler, projects);
  const local = async () => {
    await page.getByLabel("プロジェクト ID", { exact: true }).fill("demo");
    await page.getByLabel(/^ローカルフォルダー/).fill("examples/demo");
  };
  const create = button(page, "保存して開く");
  await local();
  const form = page.locator(".primary-aws");
  await form.getByLabel("解析時に AWS と照合する").check();
  await fillTarget(form, rejected);
  await create.click();
  await page
    .getByText(/認証先の確認に失敗しました/)
    .first()
    .waitFor();
  assert.deepEqual(checks, [rejected]);
  assert.deepEqual(projects, []);
  assert.equal(
    await form.getByLabel("AWS プロファイル").inputValue(),
    rejected.profile,
  );
  assert.equal(
    await page.getByLabel(/^ローカルフォルダー/).inputValue(),
    "examples/demo",
  );
  await form.getByLabel("AWS プロファイル").fill(additional.profile);
  await create.click();
  await page.waitForURL(home);
  assert.deepEqual(checks, [rejected, additional]);
  assert.equal(projects.length, 1);
  assert.deepEqual(projects[0].aws, { ...additional, enabled: true });
  await page.goto(new URL("/", home).href);
  await local();
  await create.click();
  await page.waitForURL(home);
  assert.equal(checks.length, 2);
  assert.equal(projects.length, 2);
  assert.equal(projects[1].aws.enabled, false);
  await page.close();
  console.log(
    "AWS: save verifies new and changed destinations, never local-only forms",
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
    await diagnosticEvidence(browser);
    await returnToDiagnostics(browser);
    await investigationPreview(browser);
    await checkAwsConnections(browser);
    await saveAwsConnections(browser);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
