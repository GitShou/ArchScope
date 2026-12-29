import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { buildSync } from "esbuild";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";
import {
  coverage,
  sourceTotals,
  filterFlows,
  sequence,
  sourceLocation,
} from "../src/sourceAnalysis.ts";
import { links } from "../src/relations.ts";
import { visible } from "../src/views.ts";
import { localGraph, sharedSnapshot } from "../src/standalone.ts";
import { project } from "../src/share.ts";
import { emptySource } from "../src/runNavigation.ts";
import { flow, graph } from "./sourceSample.mjs";

const output = buildSync({
  entryPoints: [
    fileURLToPath(new URL("../src/SourcePanel.tsx", import.meta.url)),
  ],
  bundle: true,
  write: false,
  format: "cjs",
  platform: "node",
  packages: "external",
  jsx: "automatic",
  loader: { ".css": "empty" },
});

test("AI target hints for a shared caller are limited to the investigated route", () => {
  const proposal = {
    from: "http",
    to: "route",
    operation: "AppApiTarget",
    reference: "two",
    line: 7,
    file: "client.ts",
  };
  const data = { ...graph, inferred: [proposal] };
  assert.doesNotMatch(render(data), /AI 推定で根拠を確認/);
  assert.match(
    render({ ...data, inferred: [{ ...proposal, reference: "one" }] }),
    /AI 推定で根拠を確認/,
  );
  assert.doesNotMatch(
    render({
      ...data,
      inferred: [{ ...proposal, reference: "one", decision: "rejected" }],
    }),
    /AI 推定で根拠を確認/,
  );
});
const module = { exports: {} };
runInNewContext(output.outputFiles[0].text, {
  module,
  require: createRequire(import.meta.url),
});
function render(graph, target = "") {
  return renderToStaticMarkup(
    createElement(module.exports.SourcePanel, {
      graph,
      cursor: { ...emptySource, target },
    }),
  );
}

test("file support includes parser failures but excludes exclusions and reports no denominator", () => {
  const counts = sourceTotals(
    graph.application.repositories.flatMap((r) => r.languages),
  );
  assert.deepEqual(counts, {
    total: 14,
    analyzed: 6,
    failed: 2,
    unsupported: 2,
    excluded: 4,
  });
  assert.deepEqual(coverage(counts), {
    supported: 8,
    eligible: 10,
    rate: "80%",
  });
  assert.deepEqual(coverage({ ...sourceTotals([]), total: 4, excluded: 4 }), {
    supported: 0,
    eligible: 0,
    rate: "対象なし",
  });
  const html = render(graph);
  for (const value of [
    "80%",
    "8 / 10",
    "うち接続検出なし 3 件",
    "構文エラー",
    "bad.ts",
    "前回（番号未取得）",
    "今回未検出",
    "削除されたとは限りません",
    "Orders → PostgreSQL",
    "Legacy → Cache",
    "React",
    "Express",
  ])
    assert.ok(html.includes(value), value);
});

test("empty results, no connection and old analyses have distinct explanations", () => {
  assert.match(
    render({ ...graph, application: undefined }),
    /この解析履歴には/,
  );
  const empty = {
    ...graph.application,
    flows: [],
    repositories: [],
    changes: undefined,
  };
  assert.match(
    render({ ...graph, application: empty }),
    /ソースを検出できません/,
  );
  const repo = { ...graph.application.repositories[0], no_connections: 3 };
  const result = render({
    ...graph,
    application: { ...empty, repositories: [repo] },
  });
  assert.match(result, /ソースは解析できましたが/);
  assert.match(result, /比較できる前回/);
});

test("distinct callers with the same method and path remain selectable", () => {
  const flows = graph.application.flows;
  const ids = (...args) => filterFlows(flows, ...args).map((f) => f.id);
  assert.deepEqual(ids("GET /api/orders", ""), ["one", "two"]);
  assert.deepEqual(ids("orders", "ambiguous"), ["two"]);
  assert.deepEqual(ids("openapi.yaml", "spec_only"), ["three"]);
  assert.deepEqual(ids("PUT", "implementation_only"), ["four"]);
  assert.deepEqual(ids("", "", "database"), ["one"]);
});

test("flow and sequence distinguish deployment and API definitions from calls, retain branches and provenance", () => {
  const { actors, calls, evidence } = sequence(flow.steps);
  assert.deepEqual(
    evidence.map((s) => s.kind),
    ["container", "infrastructure", "spec"],
  );
  assert.deepEqual(
    calls.map((c) => c.step.kind),
    [
      "page",
      "hook",
      "http",
      "proxy",
      "route",
      "handler",
      "database",
      "sdk",
      "database",
    ],
  );
  assert.deepEqual(
    calls.slice(-3).map((c) => c.from),
    [5, 5, 5],
  );
  assert.equal(actors[calls[5].actor].repository, "api");
  assert.equal(sourceLocation(calls[5].step), "orders.ts:34");
  const html = render(graph);
  for (const value of [
    "静的",
    "条件付き",
    "未解決",
    "AI 推定",
    "分岐　else",
    "接続先が動的です",
    "orders.ts:41",
    "仕様・配置の根拠",
  ])
    assert.ok(html.includes(value), value);
});
test("explicit source indexes are resolved against original steps, ignoring non-executable definitions", () => {
  const stages = [
    ...flow.steps,
    { ...flow.steps.at(-1), caller: 6 },
    { ...flow.steps.at(-1), caller: 4 },
  ];
  const { calls } = sequence(stages);
  assert.equal(calls.at(-2).from, 4);
  assert.equal(calls.at(-1).from, undefined);
});

test("a linked SDK destination identifies its own step without becoming a separate call", () => {
  const target = { ...flow.steps[5], label: "Store", status: "inferred" };
  const model = sequence([
    flow.steps[8],
    flow.steps[10],
    target,
    flow.steps[9],
  ]);
  assert.equal(model.calls.length, 3);
  assert.equal(model.calls[1].target, target);
  assert.equal(model.calls[2].target, undefined);
  assert.deepEqual(model.evidence, [target]);
});
test("application and data flow views include conditional source connections without conflating AI", () => {
  const edges = links(graph, false);
  for (const mode of [3, 4]) {
    const selected = visible(graph, edges, mode, "").lines;
    assert.deepEqual(
      selected.filter((x) => x.conditional).map((x) => x.kind),
      graph.edges.map((e) => e.kind),
    );
    assert.equal(selected.filter((x) => x.inferred).length, 1);
    for (const line of selected) assert.doesNotMatch(line.label, /APP_/);
  }
});
test("application details stay outside standalone HTML and every shared projection", () => {
  const extra = {
    ...graph,
    application: { ...graph.application, technologies: ["NEVER_EXPORT"] },
  };
  assert.equal(localGraph(extra).application, undefined);
  for (const level of ["team", "external", "public"]) {
    const projection = project(
      Object.values(extra.nodes),
      links(extra, false),
      level,
    );
    const result = sharedSnapshot(projection, false);
    assert.equal(result.graph.application, undefined);
    assert.doesNotMatch(
      JSON.stringify([projection, result]),
      /NEVER_EXPORT|bad\.ts|app\/orders\/page.tsx|orders\.ts/,
    );
  }
});
