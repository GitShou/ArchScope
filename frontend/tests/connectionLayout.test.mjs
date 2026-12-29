import test from "node:test";
import assert from "node:assert/strict";
import { connectionLayout, visibleDistances } from "../src/connectionLayout.ts";

const link = (a, b) => ({ a, b, label: "connection" });
const nodeMap = (ids) => Object.fromEntries(ids.map((id) => [id, { id }]));

test("a hidden root or bridge does not change the distances of the remaining cards", () => {
  const distance = new Map([
    ["root", 0],
    ["bridge", 1],
    ["__proto__", 2],
    ["constructor", 3],
    ["target", 4],
  ]);
  const visible = visibleDistances(distance, nodeMap(["target", "__proto__"]));
  assert.deepEqual(
    [...visible],
    [
      ["__proto__", 2],
      ["target", 4],
    ],
  );
  assert.equal(visibleDistances(distance, {}).size, 0);
  assert.deepEqual(
    visibleDistances(distance, nodeMap([...distance.keys()])),
    distance,
  );
});

test("reflow removes hidden blocks, resizes the grid and reroutes surviving links", () => {
  const ids = Array.from({ length: 540 }, (_, i) => "node" + i);
  const distance = new Map(ids.map((id, i) => [id, i]));
  const links = ids.slice(1).map((id, i) => link(ids[i], id));
  const full = connectionLayout(distance, links);
  const kept = [...ids.slice(0, 2), ...ids.slice(-254)];
  const visible = visibleDistances(distance, nodeMap(kept));
  const lines = links.filter(({ a, b }) => visible.has(a) && visible.has(b));
  const smaller = connectionLayout(visible, lines);
  assert.ok(smaller.w < full.w && smaller.h < full.h);
  assert.equal(visible.get(kept[2]), 286);
  assert.deepEqual(smaller.pos[kept[2]], full.pos[ids[2]]);
  assert.equal(smaller.paths.length, 254);
  assert.deepEqual(Object.keys(smaller.pos), kept);
  for (const [i, { a, b }] of lines.entries()) {
    assert.ok(onBorder(smaller.pos[a], smaller.paths[i][0]));
    assert.ok(onBorder(smaller.pos[b], smaller.paths[i].at(-1)));
  }
  assert.deepEqual(connectionLayout(distance, links), full);
  assert.equal(
    connectionLayout(
      visibleDistances(distance, nodeMap(ids.slice(-250))),
      links.slice(-249),
    ),
    undefined,
  );
});

test("sparse distances above the visible count remain ordered with stable ties", () => {
  const distances = new Map([
    ["furthest", 1200],
    ["first", 800],
    ["second", 800],
    ["nearest", 301],
  ]);
  const lines = Array(501).fill(link("nearest", "first"));
  const layout = connectionLayout(distances, lines);
  assert.deepEqual(Object.keys(layout.pos), [
    "nearest",
    "first",
    "second",
    "furthest",
  ]);
});

test("small views, including a single isolated root, use the normal layout", () => {
  assert.equal(connectionLayout(new Map(), []), undefined);
  assert.equal(connectionLayout(new Map([["root", 0]]), []), undefined);
  const nodes = new Map(Array.from({ length: 250 }, (_, i) => [String(i), i]));
  const lines = Array(500).fill(link("0", "1"));
  assert.equal(connectionLayout(nodes, lines), undefined);
  assert.ok(connectionLayout(nodes, [...lines, link("1", "0")]));
});

test("every card is placed once in distance order, with the root first", () => {
  const ids = ["root", "__proto__", "constructor"];
  for (let i = 3; i < 250; i++) ids.push(String(i));
  const distance = new Map([["isolated", Infinity]]);
  for (let i = ids.length - 1; i >= 0; i--) distance.set(ids[i], i);
  const lines = ids.slice(1).map((id, i) => link(ids[i], id));
  lines.push(link("constructor", "__proto__"));
  const { pos, paths, w, h } = connectionLayout(distance, lines);
  const placed = Object.keys(pos).sort(
    (a, b) => pos[a].y - pos[b].y || pos[a].x - pos[b].x,
  );
  assert.deepEqual(placed, [...ids, "isolated"]);
  assert.equal(paths.length, lines.length);
  assert.ok(pos.isolated.y > pos.root.y);
  for (const [i, id] of placed.entries()) {
    const { x, y } = pos[id];
    assert.ok(x >= 0 && x + 200 <= w - 20 && y >= 0 && y + 86 <= h - 20);
    for (let j = 0; j < i; j++) {
      const other = pos[placed[j]];
      assert.ok(Math.abs(x - other.x) >= 200 || Math.abs(y - other.y) >= 86);
    }
  }
});

function onBorder(card, point) {
  const x = point.x - card.x,
    y = point.y - card.y;
  return (
    ((x === 0 || x === 200) && y > 0 && y < 86) ||
    ((y === 0 || y === 86) && x > 0 && x < 200)
  );
}

test("dense cycles and self-loops retain direction and route through gutters", () => {
  const ids = Array.from({ length: 23 }, (_, i) => "node" + i);
  const distance = new Map(ids.map((id, i) => [id, i ? 1 : 0]));
  const lines = ids.flatMap((a) => ids.map((b) => link(a, b)));
  const { pos, paths, w, h } = connectionLayout(distance, lines);
  assert.deepEqual(Object.keys(pos), ids);
  assert.equal(paths.length, lines.length);
  paths.forEach((points, i) => {
    assert.ok(onBorder(pos[lines[i].a], points[0]));
    assert.ok(onBorder(pos[lines[i].b], points.at(-1)));
    assert.notDeepEqual(points[0], points.at(-1));
    for (const [j, p] of points.entries()) {
      assert.ok(p.x >= 0 && p.x <= w - 20 && p.y >= 0 && p.y <= h - 20);
      if (!j) continue;
      const q = points[j - 1];
      assert.notEqual(p.x === q.x, p.y === q.y);
      for (const card of Object.values(pos)) {
        assert.ok(
          Math.max(p.x, q.x) <= card.x ||
            Math.min(p.x, q.x) >= card.x + 200 ||
            Math.max(p.y, q.y) <= card.y ||
            Math.min(p.y, q.y) >= card.y + 86,
        );
      }
    }
  });
});
