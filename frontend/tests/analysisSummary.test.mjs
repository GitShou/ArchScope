import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import { analysisSummary } from "../src/analysisSummary.ts";

const code = buildSync({
  entryPoints: [
    fileURLToPath(new URL("../src/documentData.ts", import.meta.url)),
  ],
  write: false,
  bundle: true,
  platform: "node",
  format: "cjs",
}).outputFiles[0].text;
const out = {};
Function("module", "require", code)(out, createRequire(import.meta.url));
const { listLinks, drawing } = out.exports;
const graph = {
  nodes: {
    a: { id: "a", logical_id: "hidden-A", type: "AWS::S3::Bucket" },
    b: { id: "b", logical_id: "hidden-B", type: "AWS::Lambda::Function" },
  },
  edges: [
    { kind: "TRAFFIC", source_id: "a", target_id: "b", status: "inactive" },
    {
      kind: "DEPENDENCY",
      source_id: "a",
      target_id: "b",
      status: "conditional",
    },
  ],
  code_operations: [
    {
      from: "b",
      to: "a",
      operation: "GetObject",
      source: { file: "hidden.py", operation_line: 2 },
    },
  ],
  diagnostics: [],
  comparison: [
    {
      node: "a",
      status: "changed",
      changes: { Memory: { design: "hidden-1", actual: "hidden-2" } },
    },
  ],
  inferred: [
    { from: "b", to: "a", operation: "GetObject", decision: "approved" },
    { from: "a", to: "b", decision: "rejected", operation: "GetItem" },
    { from: "b", to: "a", operation: "SendMessage" },
  ],
};
test("the report counts come from this run and keep inference separate", () => {
  const summary = analysisSummary(graph);
  assert.deepEqual(
    [
      summary.relations,
      summary.operations,
      summary.pending,
      summary.approved,
      summary.rejected,
      summary.changed,
    ],
    [1, 1, 1, 1, 1, 1],
  );
  assert.equal(
    analysisSummary({ ...graph, inferred: [] }).state,
    "実行記録なし",
  );
  assert.equal(
    analysisSummary({ ...graph, ai_usage: { cache_hit: true } }).state,
    "前回の推定を再利用",
  );
  assert.equal(
    analysisSummary({
      ...graph,
      diagnostics: [{ code: "AI_SETTINGS_INVALID" }],
    }).state,
    "中断・設定を確認",
  );
});
test("resource list and figures use the same active edges, code and unrejected proposals", () => {
  const nodes = Object.values(graph.nodes);
  const connections = listLinks(graph, nodes);
  assert.equal(connections.length, 4);
  assert.equal(connections.filter((r) => r.conditional).length, 1);
  assert.equal(connections.filter((r) => r.inferred).length, 2);
  assert.equal(connections.filter((r) => r.label === "GetObject").length, 1);
  assert.equal(listLinks(graph, nodes.slice(1)).length, 0);
  for (const level of ["external", "public"]) {
    const item = drawing(graph, nodes, connections, level, "hidden-title", 4);
    assert(!JSON.stringify(item).includes("hidden"));
    assert(item.nodes.every((n) => !("status" in n) && !("changes" in n)));
  }
});

test("a long numeric identifier cannot leave twelve consecutive digits in team reports", () => {
  const item = drawing(
    graph,
    [{ ...graph.nodes.a, logical_id: "Data20251201120000000000" }],
    [],
    "team",
    "図",
    4,
  );
  assert.equal(item.nodes[0].name, "Data********0000");
});

test("plan instance changes and unverified instances are counted by design resource", () => {
  const entry = {
    status: "unknown",
    instances: [{ status: "changed" }, { status: "present" }],
  };
  const a = analysisSummary({ ...graph, comparison: [entry] });
  assert.deepEqual(
    [a.comparison, a.changed, a.unknown, a.instances, a.instanceChanges],
    [1, 1, 0, 2, 1],
  );
  const b = analysisSummary({
    ...graph,
    comparison: [
      { ...entry, instances: [...entry.instances, { status: "unknown" }] },
    ],
  });
  assert.deepEqual([b.changed, b.unknown, b.instanceUnknown], [1, 1, 1]);
});
test("investigation limits, cancellation and empty targets are explicit", () => {
  for (const [reason, expected] of [
    ["api_limit", /上限/],
    ["cancelled", /中止/],
    ["no_targets", /対象なし/],
    ["error", /エラー/],
  ]) {
    assert.match(
      analysisSummary({
        ...graph,
        investigation: { reason },
        ai_usage: { api_attempts: 1 },
      }).state,
      expected,
    );
  }
});

test("missing references are counted once and separate redacted sites are retained", () => {
  const source = { line: 5, column: 19, template: "root.yml" };
  const path = "/Resources/Api/Properties/[redacted]";
  const ref = { source, source_entity: "a", path, status: "unresolved" };
  const withIssues = {
    ...graph,
    inferred: [],
    diagnostics: [
      { code: "NESTED_UNRESOLVED_REFERENCE", entity_id: "a", path, source },
    ],
    references: { first: ref },
  };
  assert.equal(analysisSummary(withIssues).diagnostics, 1);
  assert.equal(
    analysisSummary({
      ...withIssues,
      references: {
        first: ref,
        second: { ...ref, source: { ...source, line: 6 } },
      },
    }).diagnostics,
    2,
  );
});
