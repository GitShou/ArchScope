import test from "node:test";
import assert from "node:assert/strict";
import { overview, visible } from "../src/views.ts";
import { noFilter, selectionMatcher } from "../src/resourceFilter.ts";

const vm = "AWS::EC2::Instance",
  sg = "AWS::EC2::SecurityGroup",
  db = "AWS::RDS::DBInstance";
const nodes = Object.fromEntries(
  [
    ["a", vm, "Web"],
    ["b", vm, "Web"],
    ["c", sg, "Rules"],
    ["d", db, "Database"],
    ["e", "CI::Code::File", "App"],
  ].map(([id, type, logical_id]) => [
    id,
    { id, logical_id, type, source: { template: id + ".yml" } },
  ]),
);
const lines = [
  ["a", "c"],
  ["b", "c"],
  ["c", "d"],
  ["e", "a"],
].map(([a, b]) => ({ a, b, label: "関連" }));
function diagram(conditions, nearby = false, input = { nodes, lines }) {
  const filter = { ...noFilter, ...conditions };
  return overview(input, filter.query, nearby, selectionMatcher(filter));
}
test("multiple exact resource types and IDs keep only links between matching nodes", () => {
  const byType = diagram({ types: [vm, sg] });
  assert.deepEqual(Object.keys(byType.nodes), ["a", "b", "c"]);
  assert.deepEqual(byType.lines, lines.slice(0, 2));
  const byId = diagram({ ids: ["b", "c"] });
  assert.deepEqual(Object.keys(byId.nodes), ["b", "c"]);
  assert.deepEqual(byId.lines, [lines[1]]);
  assert.deepEqual(diagram({}).lines, lines);
});
test("diagram search includes definition paths and intersects with both selection groups", () => {
  const result = diagram({
    types: [vm, db],
    ids: ["b", "c", "d"],
    query: " B.YML ",
  });
  assert.deepEqual(Object.keys(result.nodes), ["b"]);
  assert.deepEqual(result.lines, []);
  const empty = diagram({ types: [sg], ids: ["b", "d"] }, true);
  assert.equal(empty.total, 0);
  assert.deepEqual(empty.lines, []);
});
test("optional neighbors are exactly one hop in the current view, after selection", () => {
  const aws = visible({ nodes }, lines, 1, "");
  const result = diagram({ ids: ["a", "b"] }, true, aws);
  assert.deepEqual(Object.keys(result.nodes), ["a", "b", "c"]);
  assert.deepEqual(result.lines, lines.slice(0, 2));
  assert.deepEqual(Object.keys(diagram({ types: [vm] }, true).nodes).sort(), [
    "a",
    "b",
    "c",
    "e",
  ]);
});
test("only the filtered set counts towards the 250 resource aggregation threshold", () => {
  const many = Array.from({ length: 251 }, (_, i) => ({
    ...nodes.a,
    id: "vm-" + i,
  }));
  const input = {
    nodes: { ...nodes, ...Object.fromEntries(many.map((n) => [n.id, n])) },
    lines,
  };
  const ids = many.map((n) => n.id);
  const summary = diagram({ ids }, false, input);
  assert.equal(summary.total, 251);
  assert.equal(summary.summary, true);
  assert.deepEqual(Object.values(summary.members).flat(), ids);
  const exact = diagram({ ids: ids.slice(1) }, false, input);
  assert.equal(exact.summary, false);
  assert.equal(exact.total, 250);
});

test("explicitly excluded services stay out of neighbors, links and counts", () => {
  const result = diagram({ ids: ["c"], excludedServices: ["RDS"] }, true);
  assert.deepEqual(Object.keys(result.nodes).sort(), ["a", "b", "c"]);
  assert.deepEqual(result.lines, lines.slice(0, 2));
  assert.equal(result.total, 3);
  assert.equal(
    diagram({ excludedServices: ["RDS", "EC2", "CI::Code"] }, true).total,
    0,
  );
});
