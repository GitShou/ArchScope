import test from "node:test";
import assert from "node:assert/strict";
import { localGraph, sharedSnapshot, renderHtml } from "../src/standalone.ts";
import { project } from "../src/share.ts";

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
