import test from "node:test";
import assert from "node:assert/strict";
import { bundleRoutes } from "../src/bundles.ts";

function fixture(count = 5) {
  const nodes = Array.from({ length: count }, (_, i) => [
    "src" + i,
    { x: 20, y: i * 130 + 50 },
  ]);
  const pos = Object.fromEntries([...nodes, ["db", { x: 460, y: 270 }]]);
  const lines = nodes.map(([id]) => ({ a: id, b: "db", label: "依存" }));
  const layout = {
    pos,
    frames: [],
    paths: lines.map(({ a, b }) => [pos[a], pos[b]]),
  };
  return { lines, layout };
}
function trunks(bundle) {
  return [...bundle.branches.values()].flatMap((b) =>
    b.trunk ? [b.trunk] : [],
  );
}
test("many incoming lines have individual branches, one arrow and a source outline", () => {
  const { lines, layout } = fixture(15),
    before = structuredClone({ lines, layout });
  const result = bundleRoutes(layout, lines, "db");
  const [common] = trunks(result);
  assert.equal(trunks(result).length, 1);
  assert.equal(common.count, 15);
  assert.equal(result.sources.size, 15);
  assert.deepEqual([...result.targets], ["db"]);
  assert.equal(result.outlines.length, 1);
  assert.deepEqual(common.arrow[1], { x: 460, y: 313 });
  for (const [i, { path }] of result.branches) {
    assert.equal(path[0].y, layout.pos[lines[i].a].y + 43);
    assert.equal(path[1].x, common.rail[0].x);
    assert.equal(path[1].y, path[0].y);
  }
  assert.deepEqual({ lines, layout }, before);
});
test("moving either end reroutes the shared arrow, including vertical and reverse approaches", () => {
  const { lines, layout } = fixture(4);
  const before = bundleRoutes(layout, lines, "db");
  layout.pos.src0 = { x: 130, y: 20 };
  layout.pos.db = { x: 540, y: 310 };
  const after = bundleRoutes(layout, lines, "db");
  assert.notDeepEqual(after.outlines, before.outlines);
  assert.deepEqual(after.branches.get(0).path[0], { x: 330, y: 63 });
  assert.deepEqual(trunks(after)[0].arrow[1], { x: 540, y: 353 });
  for (const reverse of [true, false]) {
    for (const [i, l] of lines.entries())
      layout.pos[l.a] = { x: i * 250, y: reverse ? 500 : 20 };
    layout.pos.db = { x: 350, y: reverse ? 10 : 500 };
    const verticallyAligned = bundleRoutes(layout, lines);
    const trunk = trunks(verticallyAligned)[0];
    assert.equal(trunk.count, 2);
    assert.equal(trunk.arrow[1].y, reverse ? 96 : 500);
  }
  layout.pos.db = { x: 0, y: 150 };
  for (const [i, l] of lines.entries())
    layout.pos[l.a] = { x: 440, y: 130 * i };
  assert.deepEqual(trunks(bundleRoutes(layout, lines))[0].arrow[1], {
    x: 200,
    y: 193,
  });
});
test("unrelated endpoints, parallel copies and incompatible line styles never merge", () => {
  const { lines, layout } = fixture(6);
  const mixed = lines.map((l, i) => ({
    ...l,
    conditional: i < 2,
    inferred: i >= 2 && i < 4,
  }));
  const merged = trunks(bundleRoutes(layout, mixed));
  assert.deepEqual(
    merged.map((t) => t.count),
    [2, 2, 2],
  );
  assert.equal(new Set(merged.map((t) => t.arrow[1].y)).size, 3);
  assert.equal(
    bundleRoutes(
      layout,
      lines.map((l, i) => ({ ...l, label: "op" + i })),
    ).branches.size,
    0,
  );
  assert.equal(bundleRoutes(layout, lines.slice(0, 2)).branches.size, 0);
  assert.equal(bundleRoutes(layout, Array(6).fill(lines[0])).branches.size, 0);
  assert.equal(
    bundleRoutes(
      layout,
      lines.map(({ a, b, label }) => ({ a: b, b: a, label })),
    ).branches.size,
    0,
  );
});
test("avoid routing across unrelated cards or enclosing them in the source frame", () => {
  const { lines, layout } = fixture(5);
  layout.pos.block = { x: 250, y: 50 };
  const result = bundleRoutes(layout, lines, "db");
  assert.equal(result.branches.has(0), false);
  assert.equal(trunks(result)[0].count, 4);
  delete layout.pos.block;
  layout.pos.src4.y += 140;
  layout.pos.other = { x: 20, y: 570 };
  assert.equal(bundleRoutes(layout, lines, "db").outlines.length, 0);
  delete layout.pos.other;
  layout.frames = [
    { id: "zone1", x: 0, y: 0, w: 240, h: 290 },
    { id: "zone2", x: 0, y: 295, w: 240, h: 540 },
  ];
  assert.equal(bundleRoutes(layout, lines, "db").outlines.length, 2);
});

test("selection shows incoming, outgoing and dual roles without changing edge direction", () => {
  const { layout, lines } = fixture(2);
  lines[1] = { a: "db", b: "src1", label: "依存" };
  const normal = bundleRoutes(layout, lines);
  assert.equal(normal.sources.size + normal.targets.size, 0);
  const focus = bundleRoutes(layout, lines, "db");
  assert.deepEqual([...focus.sources], ["src0", "db"]);
  assert.deepEqual([...focus.targets], ["db", "src1"]);
  assert.equal(focus.branches.size, 0);
});

test("two shared destinations keep separate junctions and source ports", () => {
  const { layout, lines } = fixture(5);
  layout.pos.other = { x: 460, y: 510 };
  lines.push(...lines.map((l) => ({ ...l, b: "other" })));
  layout.paths.push(...layout.paths);
  const grouped = bundleRoutes(layout, lines, "db");
  const [db, other] = trunks(grouped);
  assert.notEqual(db.rail[0].x, other.rail[0].x);
  assert.notEqual(
    grouped.branches.get(0).path[0].y,
    grouped.branches.get(5).path[0].y,
  );
  assert.deepEqual([...grouped.targets], ["db"]);
  assert.equal(grouped.outlines.length, 1);
});

test("without a visible selection all role markers stay hidden even when arrows are bundled", () => {
  const { layout, lines } = fixture(6);
  const focused = bundleRoutes(layout, lines, "db");
  assert.equal(trunks(focused)[0].count, 6);
  for (const selected of [undefined, "", "not-visible"]) {
    const result = bundleRoutes(layout, lines, selected);
    assert.deepEqual(result.branches, focused.branches);
    assert.equal(result.sources.size, 0);
    assert.equal(result.targets.size, 0);
    assert.deepEqual(result.outlines, []);
  }
});

test("selecting one branch never marks siblings or unrelated bundles", () => {
  const { layout, lines } = fixture(6);
  layout.pos.other = { x: 480, y: 720 };
  for (const line of lines.slice(3)) line.b = "other";
  const focus = bundleRoutes(layout, lines, "src0");
  assert.equal(trunks(focus).length, 2);
  assert.deepEqual([...focus.sources], ["src0"]);
  assert.deepEqual([...focus.targets], ["db"]);
  assert.deepEqual(focus.outlines, []);
  const dest = bundleRoutes(layout, lines, "other");
  assert.deepEqual([...dest.sources], ["src3", "src4", "src5"]);
  assert.deepEqual([...dest.targets], ["other"]);
  assert.equal(dest.outlines.length, 1);
});
