import test from "node:test";
import assert from "node:assert/strict";
import { localGraph, sharedSnapshot, renderHtml } from "../src/standalone.ts";
import { drawio, project } from "../src/share.ts";
import { detail } from "../src/levels.ts";

const secret = "EXCLUDED_PRIVATE_TEXT";
const label = '</script><script>alert("test")</script>';
const node = {
  id: "stack#One",
  logical_id: "Name123456789012",
  type: "AWS::S3::Bucket",
  source: { template: "source.yaml", body: secret },
  annotation: { label, note: secret },
  expected: { Password: secret, Protocol: "HTTPS" },
};
const graph = {
  nodes: { [node.id]: node },
  edges: [],
  diagnostics: [{ code: "test", scope: secret }],
  code_operations: [],
  history: secret,
  metadata: { private: secret },
  cfn: { stack: { fields: { password: secret } } },
  inventory: { items: [{ id: secret }] },
  comparison: [
    {
      node: node.id,
      status: "changed",
      id: secret,
      changes: { Size: { actual: secret, design: secret } },
    },
  ],
  targets: [
    { account: secret, region: "test", inventory: { items: [{ id: secret }] } },
  ],
  inferred: [
    { from: "a", to: "b", operation: "GetObject", source_digest: secret },
  ],
};
test("local snapshot keeps only report fields and escapes script terminators", () => {
  const html = renderHtml(
    { graph: localGraph(graph), dark: true },
    "void 0",
    "body{}",
  );
  assert.equal(html.includes(secret), false);
  assert.equal(html.includes(label), false);
  assert.equal(html.match(/<script/g).length, 2);
  assert.ok(html.includes("connect-src 'none'"));
  const saved = JSON.parse(
    html.match(/id="archscope-snapshot">(.+?)<\/script>/s)[1],
  );
  assert.equal(saved.graph.nodes[node.id].annotation.label, label);
  assert.equal(saved.graph.nodes[node.id].expected.Protocol, "HTTPS");
  assert.equal(saved.graph.comparison[0].status, "changed");
  assert.throws(() => renderHtml(saved, "</script>", "body{}"));
});
test("local and shared HTML carry only the approved partial flag", () => {
  const partial = { ...graph, metadata: { ...graph.metadata, partial: true } };
  assert.deepEqual(localGraph(partial).metadata, { partial: true });
  for (const level of ["team", "external", "public"]) {
    const data = sharedSnapshot(
      project([node], [], level),
      false,
      partial.metadata.partial,
    );
    assert.deepEqual(data.graph.metadata, { partial: true });
    assert(!renderHtml(data, "void 0", "body{}").includes(secret));
  }
});
test("shared HTML uses only the approved projection and no local state", () => {
  for (const level of ["team", "external", "public"]) {
    const data = sharedSnapshot(project([node], [], level), false);
    const html = renderHtml(data, "void 0", "body{}");
    for (const raw of [
      secret,
      node.id,
      "source.yaml",
      "123456789012",
      "alert(",
    ])
      assert.ok(!html.includes(raw));
    assert.equal(data.view, undefined);
    assert.equal(
      data.graph.nodes.n1.logical_id,
      level === "team"
        ? "Name********9012"
        : level === "public"
          ? "S3"
          : "S3-1",
    );
  }
});

test("summary sharing excludes manual system and collapsed group names", () => {
  const input = {
    nodes: {
      a: { id: "a", type: "External::Manual::System", logical_id: "PRIVATE_A" },
      b: { id: "b", type: "Manual::Group::Group", logical_id: "PRIVATE_B (2)" },
      c: { id: "c", type: "AWS::S3::Bucket", logical_id: "Bucket" },
    },
    lines: [{ a: "a", b: "b", label: "手動" }],
  };
  for (const depth of [1, 4]) {
    const view = detail(input, depth);
    const nodes = Object.values(view.nodes);
    const local = project(nodes, view.lines, "local");
    assert.match(local.nodes[0].name, /PRIVATE_A/);
    assert.match(local.nodes[1].name, /PRIVATE_B/);
    for (const level of ["team", "external", "public"]) {
      const projection = project(nodes, view.lines, level);
      const html = renderHtml(
        sharedSnapshot(projection, false),
        "void 0",
        "body{}",
      );
      const xml = drawio(
        projection,
        nodes.map((_, i) => ({ x: 300 * i, y: 0 })),
      );
      for (const output of [JSON.stringify(projection), html, xml])
        assert.doesNotMatch(output, /PRIVATE_[AB]/);
      assert.equal(projection.edges.length, 1);
      if (level === "team") {
        assert.equal(projection.nodes[0].name, "External-1");
        assert.equal(projection.nodes[1].name, "Manual-2");
        assert.equal(
          projection.nodes[2].name,
          depth === 1 ? "S3 × 1" : "Bucket",
        );
      }
    }
  }
});

test("shared formats retain conditional and inferred flags independently", () => {
  const nodes = [node, { ...node, id: "stack#Two" }];
  const flags = [
    { conditional: false, inferred: false },
    { conditional: true, inferred: false },
    { conditional: false, inferred: true },
    { conditional: true, inferred: true },
  ];
  const links = flags.map((flags) => ({
    a: nodes[0].id,
    b: nodes[1].id,
    ...flags,
    label: flags.conditional ? "条件付き " + secret : "TRAFFIC",
    evidence: secret,
  }));
  for (const level of ["team", "external", "public"]) {
    const data = project(nodes, links, level);
    const snapshot = sharedSnapshot(data, false);
    for (const edges of [data.edges, snapshot.sharedLinks]) {
      assert.deepEqual(
        edges.map(({ conditional, inferred }) => ({ conditional, inferred })),
        flags,
      );
      assert.ok(!JSON.stringify(edges).includes(secret));
    }
    const xml = drawio(data, [
      { x: 0, y: 0 },
      { x: 200, y: 0 },
    ]);
    const styles = [...xml.matchAll(/edge="1" parent="1" style="([^"]+)"/g)];
    assert.equal(styles.length, 4);
    assert.equal(new Set(styles.map(([, style]) => style)).size, 4);
    assert.match(styles[0][1], /dashed=0/);
    for (const [, style] of styles.slice(1)) assert.match(style, /dashed=1/);
    assert.ok(!xml.includes(secret));
  }
});

test("local HTML round trips keep bootstrap visibility without UserData", () => {
  const nodes = {
    a: { ...node, id: "a", type: "AWS::Lambda::Function" },
    b: {
      ...node,
      id: "b",
      type: "AWS::EC2::LaunchTemplate",
      bootstrap: { operations: ["EFS", secret], line: 12, body: secret },
    },
    c: { ...node, id: "c", type: "AWS::EC2::LaunchTemplate" },
  };
  const lines = [{ a: "a", b: "b", label: "依存" }];
  let saved = { ...graph, nodes };
  for (let i = 0; i < 2; i++) {
    const html = renderHtml(
      { graph: localGraph(saved), dark: false },
      "void 0",
      "body{}",
    );
    assert.ok(!html.includes(secret));
    saved = JSON.parse(
      html.match(/id="archscope-snapshot">(.+?)<\/script>/s)[1],
    ).graph;
    for (const level of [1, 2]) {
      const view = detail({ nodes: saved.nodes, lines }, level);
      const original = detail({ nodes, lines }, level);
      assert.deepEqual(Object.keys(view.nodes), Object.keys(original.nodes));
      assert.deepEqual(view.lines, original.lines);
    }
    assert.deepEqual(saved.nodes.b.bootstrap, {
      operations: ["EFS"],
      line: 12,
    });
    assert.equal(saved.nodes.c.bootstrap, undefined);
  }
});
