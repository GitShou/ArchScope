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
const { sceneFor, previewOperations } = sceneModule.exports;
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
