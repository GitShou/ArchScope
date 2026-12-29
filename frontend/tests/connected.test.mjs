import test from "node:test";
import assert from "node:assert/strict";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";
import { clear, linkKey } from "../src/editModel.ts";

const bundle = buildSync({
  entryPoints: [fileURLToPath(new URL("../src/connected.ts", import.meta.url))],
  bundle: true,
  write: false,
  platform: "node",
  format: "esm",
});
const { connectedView, withinHops } = await import(
  "data:text/javascript;base64," +
    Buffer.from(bundle.outputFiles[0].contents).toString("base64")
);

const edge = (source_id, target_id, kind = "TRAFFIC", status = "resolved") => ({
  source_id,
  target_id,
  kind,
  status,
});
const graph = (ids, edges = []) => ({
  nodes: Object.fromEntries(
    ids.map((id) => [
      id,
      {
        id,
        logical_id: id,
        type: "AWS::Lambda::Function",
        source: { template: "app.yaml" },
      },
    ]),
  ),
  edges,
  code_operations: [],
  diagnostics: [],
});

test("mixed directions, cycles and shortcuts retain every reachable edge and shortest hop count", () => {
  const g = graph(
    ["a", "b", "c", "d", "e", "f", "x", "y"],
    [
      edge("b", "a"),
      edge("b", "c"),
      edge("d", "c"),
      edge("d", "e"),
      edge("e", "a"),
      edge("d", "f"),
      edge("x", "y"),
    ],
  );
  const result = connectedView(g, "a", clear);
  const hops = { a: 0, b: 1, c: 2, d: 2, e: 1, f: 3 };
  assert.deepEqual(Object.fromEntries(result.distance), hops);
  assert.deepEqual(Object.keys(result.nodes).sort(), Object.keys(hops));
  assert.deepEqual(
    result.lines.map(({ a, b }) => a + b),
    ["ba", "bc", "dc", "de", "ea", "df"],
  );
});

test("duplicate links do not duplicate results, parallel and opposite relations remain distinct", () => {
  const g = graph(
    ["a", "b"],
    [
      edge("a", "b"),
      edge("a", "b"),
      edge("b", "a"),
      edge("a", "b", "DEPENDENCY"),
      edge("a", "b", "DEPENDENCY", "conditional"),
      edge("b", "b"),
    ],
  );
  const { lines, distance } = connectedView(g, "a", clear);
  assert.deepEqual(
    [...distance],
    [
      ["a", 0],
      ["b", 1],
    ],
  );
  assert.deepEqual(
    lines.map((x) => x.label),
    ["TRAFFIC", "TRAFFIC", "依存", "条件付き 依存"],
  );
});

test("dependencies, conditional edges, code and non-rejected inference follow the diagram relation rules", () => {
  const g = graph(
    ["a", "b", "c", "d", "e", "f", "inactive", "review", "rejected"],
    [
      edge("a", "b", "DEPENDENCY"),
      edge("c", "b", "ASSOCIATION", "conditional"),
      edge("a", "inactive", "TRAFFIC", "inactive"),
    ],
  );
  g.nodes.c.state = "unknown";
  g.code_operations.push({
    from: "d",
    to: "c",
    operation: "GetItem",
    source: { file: "handler.ts", operation_line: 5 },
  });
  const proposal = {
    from: "d",
    operation: "PutItem",
    file: "handler.ts",
    line: 7,
  };
  g.inferred = [
    { ...proposal, to: "e", decision: "pending" },
    { ...proposal, to: "f", decision: "approved" },
    { ...proposal, to: "rejected", decision: "rejected" },
    { ...proposal, to: "review", review_edge: "edge-id" },
  ];
  const { distance, lines } = connectedView(g, "a", clear);
  assert.deepEqual(Object.fromEntries(distance), {
    a: 0,
    b: 1,
    c: 2,
    d: 3,
    e: 4,
    f: 4,
  });
  assert.equal(lines.filter((x) => x.inferred).length, 2);
  assert.equal(lines.find((x) => x.kind === "code").src, "handler.ts:5");
});

test("manual additions participate across repositories without applying groups, card or link hiding", () => {
  const g = graph(["a", "b"], [edge("a", "b")]);
  g.nodes.a.repository = "frontend";
  g.nodes.b.repository = "backend";
  const edit = {
    ...clear,
    hidden: ["b", "manual"],
    muted: [linkKey({ a: "a", b: "b", kind: "TRAFFIC", label: "TRAFFIC" })],
    groups: [
      { id: "group-1", name: "group", members: ["a", "b"], closed: true },
    ],
    external: { manual: "External API" },
    added: [
      { a: "b", b: "manual", label: "HTTP" },
      { a: "a", b: "missing", label: "missing" },
    ],
  };
  const original = structuredClone({ g, edit });
  const result = connectedView(g, "manual", edit);
  assert.deepEqual(Object.fromEntries(result.distance), {
    manual: 0,
    b: 1,
    a: 2,
  });
  assert.equal(result.nodes.manual.logical_id, "External API");
  assert.equal(result.lines.length, 2);
  assert.deepEqual({ g, edit }, original);
});

test("missing roots return empty results, inactive and isolated roots cannot bridge components", () => {
  const g = graph(
    ["a", "b", "isolated", "off", "disabled", "zero"],
    [
      ...["off", "disabled", "zero"].flatMap((id) => [
        edge("a", id),
        edge(id, "b"),
      ]),
    ],
  );
  g.nodes.off.state = "false";
  g.nodes.disabled.state = "inactive";
  g.nodes.zero.tf_instances = [];
  for (const root of ["missing", "constructor"])
    assert.deepEqual(connectedView(g, root, clear), {
      nodes: {},
      lines: [],
      distance: new Map(),
    });
  for (const root of Object.keys(g.nodes))
    assert.deepEqual(connectedView(g, root, clear), {
      nodes: { [root]: g.nodes[root] },
      lines: [],
      distance: new Map([[root, 0]]),
    });
});

test("shared snapshots use only included nodes and shared lines, even for an empty list", () => {
  const g = graph(["a", "b", "c"], [edge("a", "c")]);
  const edit = {
    ...clear,
    external: { private: "secret" },
    added: [{ a: "b", b: "c", label: "manual" }],
  };
  const shared = { a: "b", b: "a", label: "public" };
  const result = connectedView(g, "a", edit, [
    shared,
    { a: "a", b: "private", label: "private" },
    { a: "b", b: "constructor", label: "not a node" },
    { a: "private", b: "c", label: "outside" },
  ]);
  assert.deepEqual(result.nodes, { a: g.nodes.a, b: g.nodes.b });
  assert.deepEqual(result.lines, [shared]);
  assert.deepEqual([...connectedView(g, "a", edit, []).distance], [["a", 0]]);
  assert.equal(connectedView(g, "private", edit, [shared]).distance.size, 0);
});

test("more than 250 resources remain individual and traversal continues to the last node", () => {
  const ids = Array.from({ length: 1024 }, (_, i) => "node-" + i);
  const g = graph(
    ids,
    ids.slice(1).map((id, i) => edge(id, ids[i])),
  );
  const result = connectedView(g, ids[0], clear);
  assert.deepEqual(Object.keys(result.nodes), ids);
  assert.equal(result.lines.length, ids.length - 1);
  assert.equal(result.distance.get(ids.at(-1)), ids.length - 1);
});

test("range counts shortest steps and preserves cross-links within its boundary", () => {
  const g = graph(
    ["a", "b", "c", "d", "e", "f", "x"],
    [
      edge("a", "b"),
      edge("c", "b"),
      edge("c", "d"),
      edge("d", "e"),
      edge("a", "e"),
      edge("d", "f"),
    ],
  );
  const component = connectedView(g, "a", clear);
  assert.deepEqual(
    [...withinHops(component, 1).distance.keys()],
    ["a", "b", "e"],
  );
  const two = withinHops(component, 2);
  assert.deepEqual(Object.fromEntries(two.distance), {
    a: 0,
    b: 1,
    c: 2,
    d: 2,
    e: 1,
  });
  assert.deepEqual(
    two.lines.map((line) => line.a + line.b),
    ["ab", "cb", "cd", "de", "ae"],
  );
  assert.equal(withinHops(component, 3), component);
  assert.equal(withinHops(component, "all"), component);
  assert.equal(component.distance.get("f"), 3);
  assert.equal(component.distance.has("x"), false);
});
