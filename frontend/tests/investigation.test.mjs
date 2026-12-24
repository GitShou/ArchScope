import test from "node:test";
import assert from "node:assert/strict";
import { buildSync } from "esbuild";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  forTarget,
  investigationTargets,
  previewRequests,
  previewExecution,
  investigationReason,
  approvalNotice,
  switchOptions,
} from "../src/investigation.ts";
import { localGraph, sharedSnapshot } from "../src/standalone.ts";
import { project } from "../src/share.ts";
import { links } from "../src/relations.ts";

const review = {
  from: "infra#Writer",
  to: "store#A",
  operation: "PutItem",
  file: "app/task.py",
  line: 4,
  model: "PRIVATE_MODEL",
  round: 2,
  confidence: "medium",
  conflict: "PRIVATE_TOKEN",
  decision: "pending",
  evidence_sites: [
    { file: "app/task.py", line: 4, kind: "call", raw: "PRIVATE_CONTEXT" },
    { file: "lib/store.py", line: 21, kind: "definition" },
  ],
};
const rival = { ...review, to: "store#B", confidence: "low" };
const plan = {
  rounds: 5,
  omitted: 3,
  plan: [
    {
      id: "e0",
      action: "inspect_source",
      from: review.from,
      to: review.to,
      status: "planned",
      sites: review.evidence_sites,
    },
    {
      id: "e1",
      action: "inspect_source",
      from: "other",
      to: rival.to,
      status: "blocked",
      reason: "scope",
      sites: [],
    },
  ],
  unresolved: [
    { id: "e0", node: review.from, to: review.to, code: "pending" },
    { id: "e1", node: "other", to: rival.to, code: "scope" },
    { id: "global", code: "input_limit" },
  ],
};
const label = (id) => id;

test("plan-only application IDs are selectable without broadening AWS mappings or renumbering requests", () => {
  const nodes = { [review.to]: "Table A" };
  const targets = investigationTargets(nodes, plan);
  assert.equal(targets.get(review.to), "Table A");
  assert.equal(targets.get(review.from), "app/task.py:4");
  assert.equal(Object.keys(nodes).length, 1);
  const requests = [{ evidence_ids: ["e0"] }, { evidence_ids: ["e1"] }];
  assert.deepEqual(previewRequests(requests, plan, rival.to), [requests[1]]);
  assert.deepEqual(previewRequests(requests, plan, ""), requests);
  assert.deepEqual(previewRequests(requests, undefined, rival.to), requests);
  assert.deepEqual(previewRequests(requests, plan, "absent"), []);
});

test("selecting either end narrows the plan and unresolved items without changing the preview", () => {
  for (const target of [review.from, review.to]) {
    const selected = forTarget(plan, target);
    assert.deepEqual(
      selected.plan.map((x) => x.id),
      ["e0"],
    );
    assert.deepEqual(
      selected.unresolved.map((x) => x.id),
      ["e0"],
    );
    assert.equal(selected.omitted, 3);
  }
  assert.equal(forTarget(plan, "").unresolved.length, 3);
  assert.equal(forTarget(plan, "stale").plan.length, 0);
  assert.match(investigationReason("source_changed"), /変更/);
  assert.match(investigationReason("NEW_LOCAL_CODE"), /NEW_LOCAL_CODE/);
});

test("empty local investigations save reasons without losing the digest, verify can still gain AWS actions", () => {
  const o = {
    ai: true,
    investigation: true,
    mode: "local",
    focus: "app",
    switch_round: 2,
  };
  const empty = {
    requests: [],
    preview_digest: "checked",
    investigation: {
      plan: [],
      unresolved: [{ id: "d0", code: "static_conflict" }],
    },
  };
  const run = previewExecution(o, empty);
  assert.equal(run.noActions, true);
  assert.equal(run.options.ai, true);
  assert.equal(run.options.investigation, true);
  assert.equal(run.options.preview_digest, "checked");
  const verify = previewExecution({ ...o, mode: "verify" }, empty);
  assert.equal(verify.noActions, false);
  assert.equal(verify.options.ai, true);
  const plain = previewExecution({ ...o, investigation: false }, empty);
  assert.equal(plain.options.ai, false);
  assert.equal(plain.options.switch_round, 0);
});

test("approval confirmation names the selected destination and warns about competing decisions", () => {
  assert.match(
    approvalNotice([review, rival], 0, "approved", label),
    /store#A.*1 件.*却下/s,
  );
  assert.equal(
    approvalNotice([review, rival], 0, "rejected", label),
    undefined,
  );
  assert.equal(
    approvalNotice([{ ...review, conflict: undefined }], 0, "approved", label),
    undefined,
  );
});

test("disabling investigation clears every hidden switch field, never reuses rates across providers", () => {
  const o = {
    ai: true,
    investigation: true,
    provider: "openai",
    rounds: 6,
    switch_model: "other",
    switch_round: 3,
    switch_input_rate: "1",
    switch_output_rate: "2",
  };
  const off = {
    switch_round: 0,
    switch_model: "",
    switch_input_rate: "",
    switch_output_rate: "",
  };
  for (const patch of [
    { ai: false },
    { investigation: false },
    { provider: "bedrock" },
    { switch_round: 0 },
    { rounds: 2 },
  ])
    assert.deepEqual(switchOptions(o, patch), off);
  assert.equal(switchOptions(o, { rounds: 4 }).switch_round, 3);
  assert.equal(switchOptions(o, { rounds: 4 }).switch_input_rate, "1");
  const changed = switchOptions(o, { switch_model: "third" });
  assert.equal(changed.switch_input_rate, "");
  assert.equal(changed.switch_output_rate, "");
  assert.equal(
    switchOptions({ ...o, provider: "codex" }, {}).switch_input_rate,
    "",
  );
});

test("local HTML keeps read-only confidence and sites, never opaque IDs, settings, models or history", () => {
  const graph = {
    nodes: Object.fromEntries(
      [review.from, review.to, rival.to].map((id) => [
        id,
        {
          id,
          type: "AWS::Lambda::Function",
          logical_id: id.slice(-1),
          source: { template: "infra/PRIVATE_FILE" },
        },
      ]),
    ),
    edges: [],
    code_operations: [],
    diagnostics: [],
    inferred: [review, rival],
    investigation: { history: [{ raw: "PRIVATE_LOG" }] },
    ai_usage: { model: "PRIVATE_MODEL" },
  };
  const out = localGraph(graph);
  assert.equal(out.inferred[0].confidence, "medium");
  assert.equal(out.inferred[0].evidence_sites[1].line, 21);
  assert.ok(out.inferred[0].conflict);
  assert.equal(out.inferred[0].conflict, out.inferred[1].conflict);
  assert.equal(out.nodes[review.from].source.template, "infra/PRIVATE_FILE");
  assert.doesNotMatch(
    JSON.stringify(out),
    /PRIVATE_(?:TOKEN|LOG|MODEL|CONTEXT)|investigation|ai_usage/,
  );
  const inferred = links(graph, true);
  assert.equal(inferred.length, 2);
  assert.ok(inferred.every((line) => line.inferred));
  for (const level of ["team", "external", "public"]) {
    const shared = sharedSnapshot(
      project(Object.values(graph.nodes), inferred, level),
      false,
    );
    assert.ok(shared.sharedLinks.every((line) => line.inferred));
    assert.doesNotMatch(
      JSON.stringify(shared),
      /PRIVATE_|evidence_sites|confidence|conflict|investigation|task\.py|store\.py/,
    );
  }
});

function render(name, props) {
  const bundle = buildSync({
    entryPoints: [
      fileURLToPath(new URL("../src/InvestigationPanel.tsx", import.meta.url)),
    ],
    bundle: true,
    platform: "node",
    packages: "external",
    format: "cjs",
    write: false,
  });
  const module = { exports: {} };
  runInNewContext(bundle.outputFiles[0].text, {
    module,
    require: createRequire(import.meta.url),
  });
  return renderToStaticMarkup(createElement(module.exports[name], props));
}

test("history supports legacy records while omitting arbitrary response text", () => {
  const data = {
    reason: "limit",
    intent: ["code"],
    history: [
      {
        node: "task",
        round: 1,
        action: "inspect_source",
        result: { arguments: 2, private: "PRIVATE_RESPONSE" },
      },
    ],
  };
  const html = render("InvestigationHistory", { data, label });
  assert.match(html, /ラウンド上限/);
  assert.match(html, /引数.*2/);
  assert.doesNotMatch(html, /PRIVATE_RESPONSE|undefined/);
});

test("AWS requests blocked by quota are shown separately from budget and source limits", () => {
  const data = {
    reason: "api_limit",
    intent: ["code"],
    history: [],
    rounds: 4,
    plan: [
      {
        id: "a0",
        action: "describe_instances",
        from: "host",
        status: "blocked",
        reason: "api_limit",
        sites: [],
      },
    ],
    unresolved: [
      { id: "a0", node: "host", code: "api_limit" },
      { id: "d1", code: "INVESTIGATION_SOURCE_LIMIT" },
      { id: "d2", code: "TF_EXPRESSION_UNRESOLVED" },
      { id: "d3", code: "WORKFLOW_TARGET_UNRESOLVED" },
    ],
  };
  const html = render("InvestigationHistory", { data, label });
  assert.match(html, /調査不可.*AWS API の呼び出し上限/s);
  assert.match(html, /関連ファイル・候補探索の上限/);
  assert.match(html, /Terraform の式を解決できません/);
  assert.match(html, /ワークフローの実行先/);
  assert.doesNotMatch(html, /予算上限|undefined|api_limit/);
});

test("history links action IDs to the correct destination and displays proof counts", () => {
  const data = {
    ...plan,
    reason: "source_changed",
    intent: ["code"],
    history: [
      {
        node: review.from,
        id: "e0",
        round: 1,
        action: "inspect_source",
        model: "first",
        result: { files: 2, sites: 4, methods: 1, cross_repository: true },
      },
    ],
  };
  const html = render("InvestigationHistory", { data, label });
  assert.match(html, /根拠ファイルが変更されたため停止/);
  assert.match(
    html,
    /実行した操作.*store#A.*first.*ファイル 2.*根拠箇所 4.*メソッド 1.*複数リポジトリ/s,
  );
});

test("application source investigation labels stages and numeric facts in Japanese", () => {
  const kinds = [
    "page",
    "component",
    "hook",
    "http",
    "proxy",
    "route",
    "container",
    "spec",
  ];
  const sites = kinds.map((kind, i) => ({
    kind,
    file: "demo.ts",
    line: i + 1,
  }));
  const data = {
    ...plan,
    plan: [{ ...plan.plan[0], sites }],
    reason: "complete",
    intent: ["code"],
    history: [
      {
        node: review.from,
        id: "e0",
        round: 1,
        action: "inspect_source",
        result: {
          configuration_files: 3,
          routes: 2,
          proxies: 1,
          containers: 0,
          other: "NEVER_PRINT",
        },
      },
    ],
  };
  const html = render("InvestigationHistory", { data, label });
  assert.match(
    html,
    /画面.*コンポーネント.*フック.*HTTP 呼び出し.*プロキシ.*ルーター.*コンテナ.*API 仕様/s,
  );
  assert.match(html, /設定ファイル 3.*API ルート 2.*プロキシ 1.*コンテナ 0/s);
  assert.doesNotMatch(html, /NEVER_PRINT/);
});

test("preview shows planned evidence and omissions, not filtered rows or credentials", () => {
  const html = render("InvestigationPlan", {
    data: plan,
    label,
    target: review.to,
    preview: true,
  });
  assert.match(html, /調査計画.*1 件/);
  assert.match(html, /全体で 3 件を省略/);
  assert.match(html, /lib\/store.py:21/);
  assert.doesNotMatch(html, /store#B|other|PRIVATE_/);
});

test("the review keeps conflicted proposals tentative and leaves decisions pending by default", () => {
  const html = render("ReviewList", {
    rows: [review, rival],
    label,
    readOnly: false,
    review: () => {},
  });
  assert.match(html, /未解消の競合（1 組）/);
  assert.match(html, /未確認のまま保留/);
  assert.match(html, /推定の判定 2/);
});

test("review displays evidence, conflicts and confidence without allowing an offline decision", () => {
  const html = render("ReviewCard", {
    rows: [review, rival],
    index: 0,
    label,
    readOnly: true,
  });
  assert.match(html, /競合/);
  assert.match(html, /信頼度.*中/);
  assert.match(html, /lib\/store.py:21/);
  assert.doesNotMatch(html, /PRIVATE_CONTEXT|PRIVATE_TOKEN|<select/);
});

test("per-model usage separates costs, unknown usage and reservations", () => {
  const models = [
    {
      model: "first",
      start_round: 1,
      requests: 1,
      api_attempts: 1,
      estimated_usd: "0.044",
    },
    {
      model: "second",
      start_round: 2,
      requests: 1,
      api_attempts: 1,
      usage_unknown: true,
      estimated_usd: "0",
      reserved_usd: "0.20",
    },
  ];
  const html = render("ModelUsage", { models });
  assert.match(html, /first.*0.044.*second.*未取得.*予約.*0.20/s);
  assert.doesNotMatch(html, /推定 USD 0<|0 tokens/);
});
