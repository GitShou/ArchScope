import test from "node:test";
import assert from "node:assert/strict";
import {
  connectionCamera,
  connectionZoom,
  panAxis,
  wheelFactor,
  zoomAxis,
} from "../src/zoom.ts";

test("only the root resets zoom, while list navigation preserves it and diagram selection stays put", () => {
  const pos = { root: { x: 1, y: 2 }, row: { x: 101, y: 202 } };
  assert.deepEqual(connectionCamera("root", "root", pos), {
    mode: "zoom",
    x: 101,
    y: 45,
  });
  assert.deepEqual(connectionCamera("root", { id: "row" }, pos), {
    mode: "center",
    x: 201,
    y: 245,
  });
  assert.deepEqual(connectionCamera("root", "root", {}), { mode: "fit" });
  assert.equal(connectionCamera("root", null, pos), undefined);
  assert.equal(connectionCamera("root", { id: "hidden" }, pos), undefined);
});

test("wheel direction, line and page units and small deltas", () => {
  assert.equal(wheelFactor(-100, 0, 600), 1.3);
  assert.equal(wheelFactor(1, 2, 600), 1 / 1.3);
  assert.equal(wheelFactor(-3, 1, 600), wheelFactor(-48, 0, 600));
  assert.ok(wheelFactor(-1, 0, 600) > 1 && wheelFactor(-1, 0, 600) < 1.3);
});
test("cursor anchor survives scrolling and shrinking below fit at edges", () => {
  for (const [from, to, origin] of [
    [1, 1.3, 0],
    [3, 2, -1200],
    [1, 0.5, 0],
    [0.5, 1, 225],
    [2, 1.5, -1000],
  ]) {
    for (const cursor of [0, 7, 300.5, 998, 1000]) {
      const { before, after, scroll } = zoomAxis(
        1000,
        origin,
        cursor,
        to / from,
        to,
      );
      assert.ok(before >= 0 && after >= 0 && scroll >= 0);
      assert.ok(before + 1000 * to + after >= scroll + 1000 - 1e-6);
      assert.ok(
        Math.abs((cursor - origin) / from - (cursor - before + scroll) / to) <
          1e-6,
      );
    }
  }
});

test("buttons preserve the canvas midpoint across zoom and scroll", () => {
  for (const [size, initial, from] of [
    [1115, 0, 1],
    [578.46875, -81, 1.69],
    [1115, 170, 0.5],
  ]) {
    const center = size / 2;
    const point = (center - initial) / from;
    let origin = initial,
      zoom = from;
    for (const next of [2.197, 1.3, 1, 0.5, from]) {
      const { before, scroll } = zoomAxis(
        size,
        origin,
        undefined,
        next / zoom,
        next,
      );
      origin = before - scroll;
      zoom = next;
      assert.ok(Math.abs(origin + point * zoom - center) < 1e-6);
    }
  }
});

test("panning follows the mouse at every scale and keeps the diagram reachable", () => {
  for (const zoom of [0.5, 1, 1.3, 16]) {
    const size = 800;
    const origin = (size - size * zoom) / 2;
    for (const delta of [-132, 141, 0]) {
      const { before, scroll, after } = panAxis(size, origin, delta, zoom);
      assert.ok(Math.abs(before - scroll - origin - delta) < 1e-6);
      assert.ok(before + size * zoom + after >= scroll + size - 1e-6);
    }
    assert.equal(panAxis(size, origin, 1e6, zoom).before, size - 48);
    assert.equal(panAxis(size, origin, -1e6, zoom).scroll, size * zoom - 48);
  }
});

test("the connection root stays readable on wide, tall and very long diagrams", () => {
  for (const layout of [
    { w: 5240, h: 3188 },
    { w: 2600, h: 12500 },
    { w: 81000, h: 480 },
  ]) {
    const fit = Math.min(1020 / layout.w, 749 / layout.h);
    const zoom = connectionZoom(1020, 749, 50, layout);
    assert.ok(zoom > 1);
    assert.ok(Math.abs(200 * zoom * fit - 240) < 0.01);
  }
});

test("small diagrams take a zoom step with room for controls on narrow screens", () => {
  assert.equal(connectionZoom(960, 700, 50, { w: 700, h: 436 }), 1.3);
  const fit = Math.min(290 / 5240, 190 / 3188);
  const zoom = connectionZoom(290, 190, 36, { w: 5240, h: 3188 });
  assert.ok(200 * fit * zoom >= 180 && 200 * fit * zoom < 290);
  assert.ok(86 * fit * zoom <= 190 - 2 * 36 - 20);
  assert.equal(connectionZoom(0, 0, 0, { w: 700, h: 436 }), 1);
});
