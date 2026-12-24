import test from "node:test";
import assert from "node:assert/strict";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";
import { clear, applyEdits } from "../src/editModel.ts";
import { position } from "../src/position.ts";
import { bundleRoutes } from "../src/bundles.ts";

const built = buildSync({
  entryPoints: [
    fileURLToPath(new URL("../src/diagramProposal.ts", import.meta.url)),
  ],
  bundle: true,
  write: false,
  format: "esm",
  platform: "node",
});
const { planEdits, diagramDiff, measureDiagram } = await import(
  "data:text/javascript;base64," +
    Buffer.from(built.outputFiles[0].contents).toString("base64")
);
const base = {
  w: 1300,
  h: 650,
  paths: [],
  frames: [],
  pos: {
    a: { x: 50, y: 50 },
    b: { x: 290, y: 160 },
    c: { x: 750, y: 270 },
    other: { x: 1000, y: 50 },
  },
};
const ids = ["a", "b", "c"];
const input = { edit: clear, level: 2, selection: ids, base, lines: [] };
const row = { kind: "align", ids, axis: "y" };
const even = { kind: "distribute", ids: ["b", "a", "c"], axis: "x" };
const shift = { kind: "move", ids, dx: 10, dy: 25 };
const group = { kind: "group", id: "group-abc", ids: ["a", "b"], name: "購入" };
const fold = { kind: "collapse", id: group.id, ids: group.ids };

function rejected(plan, ops, pattern) {
  const before = structuredClone(plan);
  const result = planEdits(plan, ops);
  assert.match(result.issues[0], pattern);
  assert.equal(result.edit, plan.edit);
  assert.deepEqual(plan, before);
}

test("partial adoption is always recalculated against the same automatic layout", () => {
  const plan = structuredClone(input);
  const result = planEdits(plan, [row, even, shift]);
  assert.deepEqual(result.issues, []);
  const pins = result.edit.levels["2"];
  assert.deepEqual(pins, {
    a: { x: 60, y: 75 },
    b: { x: 410, y: 75 },
    c: { x: 760, y: 75 },
  });
  assert.deepEqual(position(base, [], pins).pos, {
    ...pins,
    other: base.pos.other,
  });
  assert.deepEqual(planEdits(plan, [even]).edit.levels["2"], {
    b: { x: 400, y: 160 },
  });
  assert.deepEqual(planEdits(plan, []).edit, clear);
  assert.deepEqual(plan, input);
});

test("an unchanged fixed anchor may be used, but a later move is atomic and needs an unlock", () => {
  const edit = {
    ...clear,
    levels: { 2: { a: base.pos.a } },
    pins: { other: base.pos.other },
  };
  const plan = { ...input, edit };
  assert.deepEqual(planEdits(plan, [row]).issues, []);
  rejected(plan, [row, shift], /2件目.*固定/);
  const unlocked = planEdits(plan, [{ kind: "unpin", ids: ["a"] }, shift]);
  assert.deepEqual(unlocked.issues, []);
  assert.equal(unlocked.edit.pins, edit.pins);
  assert.deepEqual(unlocked.edit.levels[2].a, { x: 60, y: 75 });
  rejected(input, [{ kind: "pin", ids: ["b"] }, even], /固定/);
  const legacy = planEdits({ ...input, level: 4 }, [
    { kind: "pin", ids: ["b"] },
  ]);
  assert.deepEqual(legacy.edit.pins, { b: base.pos.b });
  assert.deepEqual(legacy.edit.levels, {});
});

test("all destinations must be in the original frame and free of unselected cards", () => {
  const frame = { id: "vpc", x: 0, y: 0, w: 300, h: 180 };
  const framed = { ...input, base: { ...base, frames: [frame] } };
  rejected(framed, [{ ...shift, ids: ["a"], dx: 70 }], /枠/);
  rejected(input, [row, { ...shift, dx: 200, dy: 0 }], /重な/);
  rejected(input, [{ ...shift, ids: ["a", "other"] }], /選択外/);
  rejected(input, [{ ...even, ids: ["a", "b"] }], /3枚/);
  rejected(input, [{ ...shift, dx: NaN }], /有限/);
  rejected(input, [{ ...shift, ids: ["a", "a"] }], /選択/);
  for (const id of ["summary:a", "aggregate:b"]) {
    const auto = {
      ...input,
      selection: [id],
      base: { ...base, pos: { [id]: base.pos.a } },
    };
    rejected(auto, [{ kind: "pin", ids: [id] }], /自動集約/);
  }
});

test("a previously rejected pin cannot silently reactivate outside the operation", () => {
  const edit = { ...clear, pins: { other: base.pos.a } };
  const plan = { ...input, level: 4, edit };
  rejected(plan, [{ ...shift, ids: ["a"], dx: 0, dy: 190 }], /対象外/);
});

test("fold requires the complete group, expand requires its selected card", () => {
  const folded = planEdits(input, [group, fold]);
  assert.deepEqual(folded.issues, []);
  assert.equal(folded.edit.groups[0].closed, true);
  rejected(input, [fold], /全メンバー/);
  rejected(input, [group, { ...fold, ids: ["a"] }], /全メンバー/);
  rejected(
    input,
    [group, { ...group, id: "group-bbb", name: "再利用" }],
    /未所属/,
  );
  rejected(input, [group, fold, shift], /非表示/);
  rejected(
    { ...input, edit: { ...clear, pins: { a: base.pos.a } } },
    [group],
    /固定/,
  );
  const closed = {
    ...input,
    edit: folded.edit,
    selection: [group.id],
    base: { ...base, pos: { [group.id]: base.pos.a, c: base.pos.c } },
  };
  const opened = planEdits(closed, [
    { kind: "expand", id: group.id, ids: [group.id] },
  ]);
  assert.deepEqual(opened.issues, []);
  assert.equal(opened.edit.groups[0].closed, false);
  assert.equal(folded.edit.groups[0].closed, true);
});

test("folded links retain the original source and every constituent evidence record", () => {
  const internal = { a: "a", b: "b", label: "参照", conditional: true };
  const outward = { a: "b", b: "c", label: "取得", inferred: true };
  const lines = [
    { ...internal, parts: [internal, { ...internal, kind: "TRAFFIC" }] },
    outward,
  ];
  const nodes = Object.fromEntries(
    Object.keys(base.pos).map((id) => [id, { id, type: "X" }]),
  );
  const edit = planEdits(input, [group, fold]).edit;
  const before = { layout: base, lines, edit: clear };
  const after = {
    layout: {
      ...base,
      pos: { [group.id]: base.pos.a, c: base.pos.c, other: base.pos.other },
    },
    lines: applyEdits({ nodes }, lines, edit).lines,
    edit,
  };
  const diff = diagramDiff(before, after, 2);
  assert.deepEqual(diff.hidden, group.ids);
  assert.deepEqual(diff.shown, [group.id]);
  assert.deepEqual(diff.lost, lines[0].parts);
  assert.deepEqual(diff.redirected, [outward]);
  assert.deepEqual(diff.groups, [group.name]);
  assert.equal(diff.otherLevels, true);
  const reverse = diagramDiff(after, before, 2);
  assert.deepEqual(reverse.added, lines[0].parts);
  assert.deepEqual(reverse.lost, []);
  assert.equal(reverse.redirected[0].a, "b");
});

test("diff compares measured positions, not the raw requested pins", () => {
  const edit = {
    ...clear,
    levels: { 2: { a: base.pos.other, b: base.pos.b } },
  };
  const after = { layout: position(base, [], edit.levels[2]), lines: [], edit };
  const diff = diagramDiff({ layout: base, lines: [], edit: clear }, after, 2);
  assert.deepEqual(diff.moved, []);
  assert.deepEqual(diff.fixed, ["a", "b"]);
  assert.equal(diff.otherLevels, false);
});

test("metrics use strict intersections and overlaps; unmeasured diagrams do not claim zero", () => {
  const lines = [
    { a: "a", b: "b" },
    { a: "c", b: "d" },
  ];
  const layout = {
    ...base,
    pos: { ...base.pos, d: { x: 951, y: 50 } },
    paths: [
      [
        { x: 0, y: 10 },
        { x: 40, y: 10 },
      ],
      [
        { x: 20, y: 0 },
        { x: 20, y: 20 },
      ],
    ],
  };
  assert.deepEqual(measureDiagram(layout, lines), {
    cards: 5,
    links: 2,
    crossings: 1,
    overlaps: 1,
  });
  layout.paths[0][1].x = 20;
  assert.equal(measureDiagram(layout, lines).crossings, 0);
  assert.equal(measureDiagram(base, lines).crossings, null);
  assert.equal(measureDiagram(base, Array(501).fill(lines[0])).crossings, null);
});

test("metrics count rendered bundles rather than the original crossing paths", () => {
  const pos = {
    a: { x: 0, y: 0 },
    b: { x: 0, y: 100 },
    c: { x: 0, y: 200 },
    db: { x: 650, y: 100 },
  };
  const layout = {
    ...base,
    pos,
    paths: [
      [
        { x: 0, y: 0 },
        { x: 800, y: 400 },
      ],
      [
        { x: 0, y: 400 },
        { x: 800, y: 0 },
      ],
      [
        { x: 0, y: 10 },
        { x: 800, y: 10 },
      ],
    ],
  };
  const lines = ids.map((a) => ({ a, b: "db", label: "送信" }));
  assert.equal(bundleRoutes(layout, lines).branches.size, 3);
  assert.equal(measureDiagram(layout, lines).crossings, 0);
});
