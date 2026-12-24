import assert from "node:assert/strict";
import test from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { drawio, project } from "../src/share.ts";
import { sharedSnapshot, renderHtml } from "../src/standalone.ts";

const built = buildSync({
  stdin: {
    contents:
      'export {prepareView} from "./viewModel"; export {clear} from "./editModel"; export {noFilter} from "./resourceFilter";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)),
  },
  bundle: true,
  write: false,
  platform: "node",
  packages: "external",
});
const module = {};
new Function("module", "require", built.outputFiles[0].text)(
  module,
  createRequire(import.meta.url),
);
const { prepareView, clear, noFilter } = module.exports;

const cards = [
  "Lambda::Function",
  "Lambda::Function",
  "Lambda::Function",
  "S3::Bucket",
  "DynamoDB::Table",
].map((kind, i) => ({
  id: "SECRET_KEY" + i,
  logical_id: "App" + i,
  type: "AWS::" + kind,
  repository: "SECRET_REPO",
  source: { template: "SECRET_PATH" },
  annotation: { label: "SECRET_ALIAS", note: "SECRET_NOTE" },
}));
const connections = [
  [0, 3],
  [1, 3],
  [2, 4],
].map(([i, j]) => ({
  a: cards[i].id,
  b: cards[j].id,
  label: "SECRET_ACTION",
  evidence: "SECRET_LOCATION",
  conditional: i < 2,
  inferred: i === 2,
}));

test("the four shared views only aggregate approved vertices and edges", () => {
  for (const level of ["team", "external", "public"]) {
    const data = project(cards, connections, level);
    const snapshot = sharedSnapshot(data, false);
    const original = JSON.stringify(snapshot);
    assert.doesNotMatch(renderHtml(snapshot, "void 0", "body{}"), /SECRET/);
    for (const depth of [4, 2, 1, 3, 4]) {
      const scene = prepareView(snapshot.graph, {
        diagram: true,
        depth,
        mode: 0,
        stack: "",
        repository: "",
        inferred: true,
        sharedLinks: snapshot.sharedLinks,
        filter: noFilter,
        edit: clear,
      });
      assert.equal(scene.placement, undefined);
      assert.equal(scene.nodes.length, [0, 2, 3, 4, 5][depth]);
      assert.equal(scene.lines.length, depth === 4 ? 3 : 2);
      assert.ok(
        scene.lines.some((e) => e.conditional) &&
          scene.lines.some((e) => e.inferred),
      );
      assert.doesNotMatch(JSON.stringify(scene), /SECRET/);
      if (level !== "team")
        assert.doesNotMatch(
          JSON.stringify(scene),
          /App\d|AWS::Lambda::Function/,
        );
      if (depth === 4)
        assert.deepEqual(
          scene.nodes.map((n) => n.logical_id),
          data.nodes.map((n) => n.name),
        );
      else
        assert.deepEqual(
          Object.values(scene.members).flat().sort(),
          data.nodes.map((n) => n.id),
        );
    }
    assert.equal(JSON.stringify(snapshot), original);
  }
});

test("the hidden settings of two anonymous diagrams cannot affect their shared levels", () => {
  const alternate = cards.map((n, i) => ({
    ...n,
    type: i < 3 ? "AWS::Lambda::Alias" : n.type,
    stack_id: "private/" + i,
  }));
  const reduced = (list) => {
    const snapshot = sharedSnapshot(
      project(list, connections, "public"),
      false,
    );
    return [1, 2, 3, 4].map((depth) => {
      const result = prepareView(snapshot.graph, {
        diagram: true,
        depth,
        mode: 0,
        sharedLinks: snapshot.sharedLinks,
        filter: noFilter,
        edit: clear,
      });
      return [result.nodes, result.lines, result.members];
    });
  };
  assert.deepEqual(reduced(cards), reduced(alternate));
});

test("draw.io nests editable vertices, preserves bend points and omits hidden frame IDs and names", () => {
  const subset = cards.slice(0, 3);
  const links = [
    [0, 1],
    [1, 2],
  ].map(([a, b]) => ({
    a: subset[a].id,
    b: subset[b].id,
    label: "DATA_ACCESS",
    conditional: true,
  }));
  const locations = [
    { x: 100, y: 150 },
    { x: 500, y: 130 },
    { x: 1000, y: 100 },
  ];
  const frames = [
    {
      id: "SECRET_FRAME1",
      kind: "Group",
      x: 40,
      y: 60,
      w: 720,
      h: 230,
      label: 'SECRET_GROUP<&"',
    },
    {
      id: "SECRET_FRAME2",
      kind: "Region",
      x: 10,
      y: 20,
      w: 810,
      h: 400,
      label: "SECRET_REGION",
    },
  ];
  const paths = [
    [
      { x: 300, y: 193 },
      { x: 410, y: 193 },
      { x: 410, y: 173 },
      { x: 500, y: 173 },
    ],
    [
      { x: 700, y: 173 },
      { x: 890, y: 173 },
      { x: 890, y: 143 },
      { x: 1000, y: 143 },
    ],
  ];
  for (const level of ["local", "team", "external", "public"]) {
    const xml = drawio(project(subset, links, level), locations, {
      frames,
      paths,
      local: level === "local",
    });
    assert.match(xml, /id="g1"[^>]*vertex="1" parent="1"/);
    assert.match(xml, /id="g2"[^>]*vertex="1" parent="g1"/);
    assert.match(
      xml,
      /id="n1"[^>]*vertex="1" parent="g2"[^>]*><mxGeometry x="60" y="90" width="200" height="86"/,
    );
    assert.match(xml, /id="n3"[^>]*vertex="1" parent="1"/);
    assert.match(xml, /source="n1" target="n2" edge="1" parent="g2"/);
    assert.match(xml, /source="n2" target="n3" edge="1" parent="1"/);
    assert.match(xml, /<mxPoint x="370" y="133"\/>/);
    assert.match(xml, /<mxPoint x="920" y="203"\/>/);
    assert.doesNotMatch(xml, /SECRET_FRAME|SECRET_KEY/);
    if (level === "local") assert.match(xml, /SECRET_GROUP&lt;&amp;&quot;/);
    else assert.doesNotMatch(xml, /SECRET/);
  }
});

test("draw.io rejects mismatched geometry, dangling endpoints and injected cell identifiers", () => {
  const data = project(cards, connections, "public");
  const positions = cards.map((_, i) => ({ x: i * 300, y: 10 }));
  assert.throws(() => drawio(data, positions, { paths: [] }));
  assert.throws(() =>
    drawio(data, positions, { frames: [{ x: 0, y: NaN, w: 100, h: 30 }] }),
  );
  assert.throws(() =>
    drawio(data, positions, { paths: [[{ x: 0, y: NaN }], [], []] }),
  );
  assert.throws(() =>
    drawio(
      { ...data, edges: [{ ...data.edges[0], to: "unknown" }] },
      positions,
    ),
  );
  const corrupt = structuredClone(data);
  corrupt.nodes[0].id = 'foo" malicious="true';
  assert.throws(() => drawio(corrupt, positions));
});
