import test from "node:test";
import assert from "node:assert/strict";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { clear } from "../src/editModel.ts";
import { position } from "../src/position.ts";

const built = buildSync({
  entryPoints: [
    fileURLToPath(new URL("../src/diagramScene.ts", import.meta.url)),
  ],
  bundle: true,
  write: false,
  platform: "node",
  packages: "external",
});
const sceneModule = {};
new Function("exports", "module", "require", built.outputFiles[0].text)(
  sceneModule,
  sceneModule,
  createRequire(import.meta.url),
);
const { sceneFor, previewOperations, visibleLayout } = sceneModule.exports;
const ids = ["a", "b", "c", "d"];
const graph = {
  nodes: Object.fromEntries(
    ids.map((id) => [
      id,
      {
        id,
        type: "AWS::Lambda::Function",
        logical_id: id,
        state: "true",
        repository: "local",
        source: { template: "example.yml" },
      },
    ]),
  ),
  edges: ["b", "c"].map((target_id) => ({
    source_id: "a",
    target_id,
    kind: "TRAFFIC",
  })),
  code_operations: [],
  diagnostics: [],
};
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
  edit: clear,
  filter: { query: "", types: [], ids: [] },
  nearby: false,
};
const group = { kind: "group", id: "group-abc", ids: ["a", "b"], name: "購入" };
const fold = { kind: "collapse", id: group.id, ids: group.ids };

test("preview and manual position() use identical placement, routes and baseline", async () => {
  const before = await sceneFor(graph, options, clear);
  const original = structuredClone(before);
  const move = { kind: "move", ids: ["a"], dx: 2, dy: 2 };
  const { scene, delta } = await previewOperations(
    graph,
    options,
    before,
    ids,
    [move],
  );
  assert.equal(scene.base, before.base);
  assert.deepEqual(
    scene.layout,
    position(before.base, before.lines, scene.edit.pins),
  );
  assert.deepEqual(delta.moved, ["a"]);
  assert.deepEqual(delta.fixed, ["a"]);
  assert.deepEqual(before, original);
});

test("a real group relayout cannot displace an unselected card or hide a fixed one", async () => {
  const before = await sceneFor(graph, options, clear);
  await assert.rejects(
    previewOperations(graph, options, before, group.ids, [group, fold]),
    /対象外/,
  );
  const edit = { ...clear, pins: { a: before.layout.pos.a } };
  const pinned = await sceneFor(graph, options, edit, before);
  await assert.rejects(
    previewOperations(graph, options, pinned, ids, [group, fold]),
    /固定/,
  );
  const { scene, delta } = await previewOperations(
    graph,
    options,
    pinned,
    ids,
    [{ kind: "unpin", ids: ["a"] }, { kind: "pin", ids: ["c"] }, group, fold],
  );
  assert.deepEqual(scene.layout.pos.c, before.layout.pos.c);
  assert.deepEqual(delta.hidden, group.ids);
  assert.deepEqual(delta.released, ["a"]);
  assert.deepEqual(delta.fixed, ["c"]);
  assert.deepEqual(
    delta.lost.map((l) => [l.a, l.b]),
    [["a", "b"]],
  );
  assert.deepEqual(
    delta.redirected.map((l) => [l.a, l.b]),
    [["a", "c"]],
  );
  const expand = { kind: "expand", id: group.id, ids: [group.id] };
  await assert.rejects(
    previewOperations(graph, options, scene, Object.keys(scene.layout.pos), [
      expand,
    ]),
    /固定位置/,
  );
  const expanded = await previewOperations(
    graph,
    options,
    scene,
    Object.keys(scene.layout.pos),
    [{ kind: "unpin", ids: ["c"] }, expand],
  );
  assert.deepEqual(expanded.delta.shown.sort(), group.ids);
});

test("a no-op does not consume a revision or overwrite the restore point", async () => {
  const before = await sceneFor(graph, options, clear);
  await assert.rejects(
    previewOperations(graph, options, before, ids, [
      { kind: "pin", ids: ["c"] },
      { kind: "unpin", ids: ["c"] },
    ]),
    /変更がありません/,
  );
});

test("an existing rejected pin remains where the manual renderer put it", async () => {
  const before = await sceneFor(graph, options, clear);
  const edit = { ...clear, pins: { a: before.layout.pos.d } };
  const rejected = await sceneFor(graph, options, edit, before);
  assert.deepEqual(rejected.layout.pos.a, before.layout.pos.a);
  const { scene } = await previewOperations(
    graph,
    options,
    rejected,
    ["b"],
    [{ kind: "pin", ids: ["b"] }],
  );
  assert.deepEqual(scene.layout.pos.a, rejected.layout.pos.a);
  assert.deepEqual(scene.edit.pins.a, edit.pins.a);
});

test("temporary hiding compacts visible cards and routes without changing the original scene", async () => {
  const base = await sceneFor(graph, options, clear);
  const edit = {
    ...clear,
    pins: {
      d: base.layout.pos.d,
      a: { x: base.layout.pos.a.x + 2, y: base.layout.pos.a.y + 2 },
    },
  };
  const original = await sceneFor(graph, options, edit, base);
  const first = original.lines[0].b;
  const hide = { ...options, hide: { ...options.filter, ids: [first, "d"] } };
  const reduced = await sceneFor(graph, hide, edit, original);
  assert.notEqual(reduced.base, original.base);
  const second = original.lines[1];
  assert.deepEqual(reduced.lines, [second]);
  assert.equal(reduced.metrics.cards, 2);
  assert.equal(reduced.metrics.links, 1);
  assert.deepEqual(reduced.full.layout, original.layout);
  assert.ok(
    reduced.layout.w * reduced.layout.h < original.layout.w * original.layout.h,
  );
  assert.deepEqual(
    Object.keys(reduced.layout.pos).sort(),
    ["a", second.b].sort(),
  );
  // A saved position below the shortened frame is clamped for display only.
  assert.equal(reduced.layout.pos.a.x, original.layout.pos.a.x);
  assert.ok(reduced.layout.pos.a.y + 86 <= reduced.layout.h);
  assert.deepEqual(reduced.edit.pins.a, original.layout.pos.a);
  const compact = await sceneFor(
    {
      ...graph,
      nodes: reduced.graph.nodes,
      edges: graph.edges.filter((e) => e.target_id === second.b),
    },
    options,
    edit,
  );
  assert.deepEqual(reduced.layout.paths, compact.layout.paths);
  assert.deepEqual(reduced.layout.pos, compact.layout.pos);
  assert.deepEqual(edit.pins.d, base.layout.pos.d);
  const restored = await sceneFor(graph, options, edit, reduced);
  assert.deepEqual(restored.layout, original.layout);
  await assert.rejects(
    previewOperations(graph, hide, reduced, ids, [
      { kind: "unpin", ids: ["d"] },
    ]),
    /選択中/,
  );
  const proposal = await previewOperations(graph, hide, reduced, ids, [
    { kind: "pin", ids: [second.b] },
  ]);
  assert.deepEqual(proposal.scene.edit.pins.d, edit.pins.d);
  assert.deepEqual(proposal.delta.fixed, [second.b]);
  assert.equal(proposal.scene.layout.pos.d, undefined);
});

test("group edits cannot silently displace a card omitted by the visibility control", async () => {
  const masked = { ...options, hide: { ...options.filter, ids: ["c", "d"] } };
  const before = await sceneFor(graph, masked, clear);
  await assert.rejects(
    previewOperations(graph, masked, before, group.ids, [group, fold]),
    /対象外/,
  );
});

test("empty boundaries and captions for hidden networks do not leak into the visible layout", () => {
  const frame = {
    x: 0,
    y: 0,
    w: 480,
    h: 240,
    id: "secret",
    kind: "VPC",
    label: "secret",
  };
  const layout = {
    pos: { a: { x: 64, y: 58 } },
    w: 1000,
    h: 240,
    frames: [frame, { ...frame, x: 500, id: "unused", label: "unused" }],
    paths: [],
    revertedPins: ["v"],
  };
  const original = {
    graph: {
      nodes: {
        ...graph.nodes,
        v: { id: "v", logical_id: "secret", type: "AWS::EC2::VPC" },
      },
    },
    lines: [],
  };
  const reduced = visibleLayout(
    layout,
    { nodes: { a: graph.nodes.a } },
    original,
  );
  assert.equal(reduced.frames.length, 1);
  assert.equal(reduced.frames[0].kind, "VPC");
  assert.equal(reduced.frames[0].label, "");
  assert.doesNotMatch(JSON.stringify(reduced), /secret|unused|revertedPins/);
  assert.equal(layout.frames[0].label, "secret");
});
