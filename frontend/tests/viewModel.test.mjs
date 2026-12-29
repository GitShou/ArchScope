import test from "node:test";
import assert from "node:assert/strict";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";
import { legacyKey, linkKey, muteKeys } from "../src/editModel.ts";
import { typeCounts } from "../src/resourceFilter.ts";

// Exercise the browser's entire transformation pipeline on synthetic data.
const bundle = buildSync({
  entryPoints: [fileURLToPath(new URL("../src/viewModel.ts", import.meta.url))],
  bundle: true,
  write: false,
  platform: "node",
  format: "esm",
});
const { prepareView, destination } = await import(
  "data:text/javascript;base64," +
    Buffer.from(bundle.outputFiles[0].contents).toString("base64")
);
const item = (id, type = "AWS::Lambda::Function") => ({
  id,
  type,
  logical_id: id,
  state: "true",
  repository: "project",
  source: { template: "demo.yaml" },
});
const graph = {
  nodes: {
    a: item("a"),
    b: item("b", "AWS::EC2::Instance"),
    c: item("c", "AWS::IAM::Role"),
  },
  edges: [
    { source_id: "a", target_id: "b", kind: "TRAFFIC", status: "conditional" },
  ],
  code_operations: [],
  diagnostics: [],
};
const edit = { hidden: [], muted: [], added: [], pins: {} };
const empty = { query: "", types: [], ids: [] };
const options = {
  diagram: true,
  repository: "",
  stack: "",
  stacks: true,
  inactive: false,
  mode: 0,
  depth: 4,
  selection: "",
  inferred: true,
  dep: false,
  edit,
  filter: empty,
  nearby: false,
};
const read = () => edit;

test("explicit navigation filters remain separate from temporary card visibility", () => {
  const grouped = {
    ...options,
    nearby: true,
    edit: {
      ...edit,
      groups: [
        { id: "group-ab", name: "Team", members: ["a", "c"], closed: true },
      ],
    },
  };
  const initial = prepareView(graph, grouped);
  const render = (excludedServices) =>
    prepareView(graph, {
      ...grouped,
      filter: { ...empty, excludedServices },
    });
  const half = render(["Lambda"]);
  assert.equal(half.subset.nodes["group-ab"].logical_id, "Team (1)");
  assert.deepEqual(half.lines, []);
  const all = render(["Lambda", "IAM"]);
  assert.deepEqual(
    all.nodes.map((n) => n.id),
    ["b"],
  );
  assert.deepEqual(all.lines, []);
  const beside = prepareView(graph, {
    ...grouped,
    filter: { ...empty, ids: ["b"], excludedServices: ["Lambda"] },
  });
  assert.deepEqual(
    beside.nodes.map((n) => n.id),
    ["b"],
  );
  const services = new Map(typeCounts(initial.diagramCandidates, true));
  assert.equal(services.get("Lambda"), 1);
  assert.equal(services.get("IAM"), 1);
  assert.equal(services.get("Manual::Group"), 1);
  assert.equal(initial.subset.nodes["group-ab"].logical_id, "Team (2)");
  assert.equal(initial.lines.length, 1);
});

test("showing CloudFormation dependencies keeps a hidden relation out of the combined line", () => {
  const cfn = {
    ...graph,
    cfn: {},
    edges: ["ASSOCIATION", "DEPENDENCY"].map((kind, i) => ({
      source_id: "a",
      target_id: "b",
      kind,
      status: "confirmed",
      reference: "ref" + i,
    })),
    references: {
      ref0: { source: { template: "demo.yaml", line: 4 } },
      ref1: { source: { template: "demo.yaml", line: 6 } },
    },
  };
  const [association] = prepareView(cfn, options).lines;
  const hidden = { ...edit, muted: [linkKey(association)] };
  assert.deepEqual(prepareView(cfn, { ...options, edit: hidden }).lines, []);
  const withDeps = { ...options, dep: true };
  const [merged] = prepareView(cfn, withDeps).lines;
  assert.equal(merged.label, "関連・依存");
  const remaining = prepareView(cfn, { ...withDeps, edit: hidden }).lines;
  assert.equal(remaining.length, 1);
  assert.equal(remaining[0].label, "依存");
  assert.equal(remaining[0].evidence, "demo.yaml:6");
  const hideBoth = { ...edit, muted: muteKeys(merged) };
  for (const dep of [true, false]) {
    assert.deepEqual(
      prepareView(cfn, { ...options, dep, edit: hideBoth }).lines,
      [],
    );
  }
  const legacy = { ...edit, muted: [legacyKey(merged)] };
  assert.deepEqual(prepareView(cfn, { ...withDeps, edit: legacy }).lines, []);
});

test("connection identity does not depend on an AI review label", () => {
  const op = {
    from: "a",
    to: "b",
    operation: "GetItem",
    file: "worker.py",
    line: 5,
  };
  const pending = prepareView({ ...graph, inferred: [op] }, options);
  const muted = [linkKey(pending.lines.find((line) => line.inferred))];
  const approved = prepareView(
    {
      ...graph,
      inferred: [
        { ...op, decision: "approved" },
        { ...op, line: 7 },
      ],
    },
    { ...options, edit: { ...edit, muted } },
  );
  assert.deepEqual(
    approved.lines
      .filter((line) => line.inferred)
      .map((line) => line.sourceLocation),
    ["worker.py:7"],
  );
});

test("a level-one view with more than 250 cards resolves to original members", () => {
  const nodes = Object.fromEntries(
    Array.from({ length: 251 }, (_, i) => [
      "id" + i,
      { ...item("id" + i), stack_id: "stack" + i },
    ]),
  );
  const view = prepareView(
    { ...graph, nodes, edges: [] },
    { ...options, depth: 1 },
  );
  assert.equal(view.filtered.summary, true);
  const members = Object.values(view.members).flat();
  assert.equal(members.length, 251);
  assert.ok(members.every((id) => view.edited.nodes[id]));
});

test("physical projection, filters, user edits, and list keep their scopes", () => {
  const config = { ...options, depth: 3, edit: { ...edit, hidden: ["b"] } };
  const result = prepareView(graph, config);
  assert.deepEqual(
    result.nodes.map((n) => n.id),
    ["a"],
  );
  assert.deepEqual(
    result.diagramCandidates.map((n) => n.id),
    ["a"],
  );
  const filtered = prepareView(graph, {
    ...config,
    filter: { ...empty, ids: ["c"] },
  });
  assert.deepEqual(
    filtered.nodes.map((n) => n.id),
    ["c"],
  );
  assert.deepEqual(filtered.diagramCandidates, filtered.nodes);
  const list = prepareView(graph, { ...config, diagram: false, depth: 4 });
  assert.deepEqual(
    list.nodes.map((n) => n.id),
    ["a", "b", "c"],
  );
  assert.equal(list.lines[0].conditional, true);
  assert.equal(list.lines[0].kind, "TRAFFIC");
});

test("filters retain the selected projection and never expand a logical view into a large overview", () => {
  const nodes = Object.fromEntries(
    Array.from({ length: 251 }, (_, i) => [
      "policy" + i,
      item("policy" + i, "AWS::S3::BucketPolicy"),
    ]),
  );
  const full = { ...graph, nodes: { ...graph.nodes, ...nodes } };
  const render = (depth, filter, mode = 1) =>
    prepareView(full, {
      ...options,
      depth,
      mode,
      filter: { ...empty, ...filter },
    });
  const withoutIam = { excludedServices: ["IAM"] };
  const grouped = prepareView(full, {
    ...options,
    depth: 3,
    filter: { ...empty, ids: ["manual"] },
    edit: {
      ...edit,
      groups: [
        {
          id: "manual",
          name: "settings",
          closed: true,
          members: ["c", "policy1"],
        },
      ],
    },
  });
  assert.equal(grouped.nodes[0].logical_id, "settings (2)");
  assert.deepEqual(
    render(2, { ids: ["a", "c"] }).nodes.map((n) => n.id),
    ["a", "c"],
  );
  const physical = render(3, withoutIam);
  assert.ok(physical.placement);
  assert.equal(physical.filtered.summary, false);
  assert.deepEqual(
    physical.nodes.map((n) => n.id),
    ["a", "b"],
  );
  assert.equal(render(2, withoutIam).filtered.summary, false);
  assert.equal(render(4, withoutIam).filtered.summary, true);
  const filtered = render(1, { query: "function" });
  assert.deepEqual(Object.values(filtered.members), [["a"]]);
  assert.equal(filtered.nodes[0].type, "Summary::Lambda::処理");
  assert.equal(render(3, { ids: ["a"] }, 2).nodes.length, 0);
  assert.deepEqual(
    render(3, { ids: ["a"] }).nodes.map((n) => n.id),
    ["a"],
  );
});

test("navigation keeps a compatible view or chooses one that displays the resource", () => {
  const network = { ...options, mode: 2 };
  assert.equal(destination(graph, "a", network, read).mode, 0);
  assert.equal(destination(graph, "b", network, read).mode, 2);
  const cfn = {
    ...graph,
    cfn: {},
    nodes: {
      ...graph.nodes,
      a: { ...graph.nodes.a, state: "false", stack_id: "other" },
    },
  };
  const next = destination(
    cfn,
    "a",
    { ...network, stack: "first", repository: "other" },
    read,
  );
  assert.equal(next.stack, "");
  assert.equal(next.repository, "");
  assert.equal(next.inactive, true);
  assert.equal(next.depth, 4);
  assert.equal(
    prepareView(cfn, next).nodes.some((n) => n.id === "a"),
    true,
  );
  assert.match(
    destination(graph, "a", network, () => ({ ...edit, hidden: ["a"] })).error,
    /非表示/,
  );
  assert.match(
    destination(graph, "a", network, () => ({
      ...edit,
      groups: [{ id: "g", members: ["a", "b"], name: "team", closed: true }],
    })).error,
    /折りたた/,
  );
});

test("navigation narrows only above 250 and avoids pulling a large neighborhood back in", () => {
  for (const count of [250, 251]) {
    const nodes = Object.fromEntries(
      Array.from({ length: count }, (_, i) => ["id" + i, item("id" + i)]),
    );
    const g = {
      ...graph,
      nodes,
      edges: Object.keys(nodes)
        .slice(1)
        .map((target_id) => ({
          source_id: "id0",
          target_id,
          kind: "TRAFFIC",
          status: "confirmed",
        })),
    };
    const next = destination(g, "id0", { ...options, nearby: true }, read);
    assert.deepEqual(next.filter.ids, count > 250 ? ["id0"] : []);
    const view = prepareView(g, next);
    assert.ok(view.subset.nodes.id0);
    assert.equal(view.filtered.summary, false);
  }
});

test("temporary hiding is a union over the finished view and never changes the picker", () => {
  const hide = {
    ...empty,
    ids: ["a"],
    types: ["AWS::EC2::Instance"],
    excludedServices: ["Lambda"],
  };
  const original = prepareView(graph, options);
  const view = prepareView(graph, { ...options, hide });
  assert.deepEqual(
    view.nodes.map((n) => n.id),
    ["c"],
  );
  assert.deepEqual(view.lines, []);
  assert.deepEqual(view.diagramCandidates, original.nodes);
  assert.deepEqual(view.beforeHide.graph, original.subset);
  assert.deepEqual(view.beforeHide.lines, original.lines);
  assert.deepEqual(
    prepareView(graph, { ...options, hide, diagram: false }).nodes,
    original.nodes,
  );
  assert.deepEqual(prepareView(graph, { ...options, hide: empty }), original);
  assert.deepEqual(view.beforeHide.graph.nodes, graph.nodes);
});

test("hiding every logical or physical card cannot promote settings or fall back to other resources", () => {
  for (const depth of [1, 2, 3]) {
    const args = { ...options, mode: 1, depth };
    const original = prepareView(graph, args);
    const view = prepareView(graph, {
      ...args,
      hide: { ...empty, excludedServices: ["Lambda", "EC2"] },
    });
    assert.ok(original.nodes.length > 0);
    assert.deepEqual(view.nodes, []);
    assert.deepEqual(view.diagramCandidates, original.nodes);
    assert.equal(view.filtered.summary, original.filtered.summary);
    assert.equal(
      view.nodes.some((n) => n.id === "c"),
      false,
    );
  }
});

test("a folded group stays intact; hiding the group removes only its incident lines", () => {
  const args = {
    ...options,
    edit: {
      ...edit,
      groups: [{ id: "team", name: "Team", closed: true, members: ["a", "c"] }],
    },
  };
  const original = prepareView(graph, args);
  const view = prepareView(graph, {
    ...args,
    hide: { ...empty, ids: ["c"], excludedServices: ["Lambda"] },
  });
  assert.deepEqual(view.nodes, original.nodes);
  assert.deepEqual(view.lines, original.lines);
  const hidden = prepareView(graph, {
    ...args,
    hide: { ...empty, ids: ["team"] },
  });
  assert.deepEqual(
    hidden.nodes.map((n) => n.id),
    ["b"],
  );
  assert.deepEqual(hidden.lines, []);
  assert.deepEqual(hidden.diagramCandidates, original.nodes);
});

test("hiding one aggregate does not expand the other 250 items into a different diagram", () => {
  const full = {
    ...graph,
    edges: [],
    nodes: Object.fromEntries(
      [
        graph.nodes.c,
        ...Array.from({ length: 250 }, (_, i) => item("fn" + i)),
      ].map((n) => [n.id, n]),
    ),
  };
  const before = prepareView(full, options);
  const view = prepareView(full, {
    ...options,
    hide: { ...empty, excludedServices: ["IAM"] },
  });
  assert.equal(before.nodes.length, 2);
  assert.equal(view.filtered.summary, true);
  assert.equal(view.nodes.length, 1);
  assert.equal(view.nodes[0].id, "aggregate:Lambda");
  assert.equal(view.members[view.nodes[0].id].length, 250);
  assert.deepEqual(view.diagramCandidates, before.nodes);
  const next = destination(
    full,
    "c",
    { ...options, hide: { ...empty, ids: ["c"] } },
    read,
  );
  assert.deepEqual(
    prepareView(full, next).nodes.map((n) => n.id),
    ["c"],
  );
});
