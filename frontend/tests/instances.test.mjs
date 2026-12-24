import { test } from "node:test";
import assert from "node:assert/strict";
import { instanceGraph } from "../src/instances.ts";

test("indexed Plan statuses follow exact anonymous identities, never the position in the response", () => {
  const g = {
    nodes: {
      x: {
        id: "x",
        logical_id: "Task",
        tf_instances: [
          { id: "x-1", index: 0 },
          { id: "x-2", index: 1 },
        ],
      },
      y: { id: "y" },
    },
    edges: [
      { source_id: "x", target_id: "y", tf_pairs: [{ from: "x-2", to: "y" }] },
    ],
    comparison: [
      {
        node: "x",
        status: "unknown",
        instances: [
          { tf_instance_id: "x-2", status: "changed" },
          { tf_instance_id: "x-1", status: "present" },
        ],
      },
    ],
  };
  const next = instanceGraph(g);
  assert.deepEqual(Object.keys(next.nodes), ["x-1", "x-2", "y"]);
  assert.equal(next.comparison.find((r) => r.node === "x-2").status, "changed");
  assert.equal(next.edges.length, 1);
  assert.equal(next.edges[0].source_id, "x-2");
  assert.equal(g.edges[0].source_id, "x");
  assert.equal(next.nodes["x-1"].logical_id, "Task [0]");
});
test("unknown pairs are not expanded into a cartesian product", () => {
  const g = {
    nodes: {
      x: {
        id: "x",
        tf_instances: [
          { id: "x-1", index: 0 },
          { id: "x-2", index: 1 },
        ],
      },
      y: { id: "y" },
    },
    edges: [{ source_id: "x", target_id: "y" }],
  };
  const result = instanceGraph(g);
  assert.deepEqual(result.edges, []);
  assert.equal(result.unmappedEdges, 1);
});

import { planIds } from "../src/plan.ts";

test("known zero suppresses members and unknown subscripts never fall back to a singleton", () => {
  const g = {
    nodes: {
      x: { id: "x", tf_instances: [] },
      y: { id: "y" },
      z: { id: "z", tf_instances: [{ id: "z1", index: 0 }] },
    },
    edges: [
      { source_id: "x", target_id: "y" },
      { source_id: "z", target_id: "y", tf_pairs: [] },
    ],
  };
  const result = instanceGraph(g);
  assert.deepEqual(Object.keys(result.nodes), ["y", "z1"]);
  assert.deepEqual(result.edges, []);
  assert.equal(result.unmappedEdges, 1);
});

test("Plan carries keyed nested modules, drops conflicts and sensitive identity values", () => {
  const item = (address, id) => ({
    mode: "managed",
    type: "aws_instance",
    address,
    values: { id },
  });
  const parent = 'module.api["foo.bar"]',
    child = "module.service[0]",
    address = parent + "." + child + ".aws_instance.web[1]";
  const resources = [
    item("aws_instance.web[1]", "one"),
    item("aws_instance.web[2]", "two"),
    item("aws_instance.web[2]", "conflict"),
    {
      ...item("aws_instance.web[3]", "SECRET"),
      sensitive_values: { id: true },
    },
  ];
  const root = {
    child_modules: [
      { address: parent, child_modules: [{ address: child, resources }] },
    ],
  };
  assert.deepEqual(planIds(root), { [address]: "one" });
  resources.push(item("module.other.aws_instance.db[4]", "wrong"));
  assert.throws(() => planIds(root));
});

import { project } from "../src/share.ts";
test("an expanded block's annotation remains local at every sharing level", () => {
  const g = {
    nodes: {
      x: {
        id: "x",
        type: "AWS::EC2::Instance",
        logical_id: "aws_instance.app",
        annotation: { label: "PRIVATE_NAME", note: "PRIVATE_NOTE" },
        tf_instances: [{ id: "one", index: 0 }],
      },
    },
    edges: [],
  };
  const nodes = Object.values(instanceGraph(g).nodes);
  assert.equal(nodes[0].logical_id, "aws_instance.app [0]");
  assert.equal(nodes[0].annotation.label, "PRIVATE_NAME [0]");
  for (const level of ["team", "external", "public"]) {
    assert.doesNotMatch(JSON.stringify(project(nodes, [], level)), /PRIVATE/);
  }
});

test("application evidence points to the selected instance and unique intermediate", () => {
  const g = {
    nodes: {
      code: { id: "code" },
      fn: { id: "fn", tf_instances: [{ id: "fn1", index: 0 }] },
      db: { id: "db", tf_instances: [{ id: "db1", index: 0 }] },
    },
    edges: [
      {
        source_id: "code",
        target_id: "db",
        evidence_sites: [{ node: "code" }, { node: "fn" }, { node: "db" }],
      },
    ],
  };
  assert.deepEqual(
    instanceGraph(g).edges[0].evidence_sites.map((s) => s.node),
    ["code", "fn1", "db1"],
  );
  assert.equal(g.edges[0].evidence_sites[2].node, "db");
});

test("placement references follow exact instance and subnet pairs", () => {
  const nodes = {
    x: {
      id: "x",
      tf_instances: [
        { id: "x0", index: 0 },
        { id: "x1", index: 1 },
      ],
    },
    s: {
      id: "s",
      tf_instances: [
        { id: "s0", index: 0 },
        { id: "s1", index: 1 },
      ],
    },
  };
  const ref = {
    source_entity: "x",
    resolved_target_ids: ["s"],
    path: "/Properties/subnet_id",
    status: "resolved",
  };
  const graph = {
    nodes,
    edges: [
      { source_id: "x", target_id: "s", tf_pairs: [{ from: "x1", to: "s0" }] },
    ],
    references: { r: ref },
  };
  const derived = Object.values(instanceGraph(graph).references).filter(
    (r) => r.source_entity !== "x",
  );
  assert.deepEqual(derived, [
    { ...ref, source_entity: "x1", resolved_target_ids: ["s0"] },
  ]);
  assert.deepEqual(graph.references.r.resolved_target_ids, ["s"]);
});

test("SDK operations follow one-to-one targets while AI decision indexes are stable", () => {
  const op = { operation: "PutItem", from: "fn", to: "db" };
  const nodes = {
    fn: { id: "fn", tf_instances: [{ id: "f0", index: 0 }] },
    db: { id: "db" },
    other: { id: "other", tf_instances: [] },
  };
  const edges = [
    { source_id: "fn", target_id: "db", tf_pairs: [{ from: "f0", to: "db" }] },
  ];
  const result = instanceGraph({
    nodes,
    edges,
    code_operations: [op],
    inferred: [{ from: "other", to: "db" }, op],
  });
  assert.deepEqual(result.code_operations, [{ ...op, from: "f0" }]);
  assert.equal(result.inferred[1].from, "f0");
  assert.equal(op.from, "fn");
});
