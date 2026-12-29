import type { Layout } from "./layout";
import type { Graph, Link } from "./model";

type Point = Layout["pos"][string];
const width = 200,
  height = 86,
  gap = 88,
  margin = 72;

// Only the first and last segments touch a card. All bends lie in the
// gutters, so even a long connection needs no search for obstructions.
function route(a: Point, b: Point, index: number): Point[] {
  const dx = Math.sign(b.x - a.x),
    dy = Math.sign(b.y - a.y);
  const offset = ((index % 5) - 2) * 6;
  const lane = 32 + offset;
  if (!dx && !dy) {
    const x = a.x + width;
    return [
      { x, y: a.y + 24 },
      { x: x + lane, y: a.y + 24 },
      { x: x + lane, y: a.y + 62 },
      { x, y: a.y + 62 },
    ];
  }
  const start = {
    x: a.x + (dx > 0 ? width : 0),
    y: a.y + height / 2 + offset,
  };
  if (!dy) {
    if (Math.abs(a.x - b.x) === width + gap)
      return [start, { x: b.x + (dx > 0 ? 0 : width), y: start.y }];
    const y = a.y + (dx > 0 ? 0 : height);
    const x1 = a.x + width / 2 + offset,
      x2 = b.x + width / 2 + offset;
    return [
      { x: x1, y },
      { x: x1, y: y - dx * lane },
      { x: x2, y: y - dx * lane },
      { x: x2, y },
    ];
  }
  const end = {
    x: b.x + width / 2 + offset,
    y: b.y + (dy > 0 ? 0 : height),
  };
  if (!dx) {
    if (Math.abs(a.y - b.y) === height + gap)
      return [{ x: end.x, y: a.y + (dy > 0 ? height : 0) }, end];
    const x = a.x + (dy > 0 ? width : 0);
    const y2 = b.y + height / 2 + offset;
    return [
      { x, y: start.y },
      { x: x + dy * lane, y: start.y },
      { x: x + dy * lane, y: y2 },
      { x, y: y2 },
    ];
  }
  const x = start.x + dx * lane,
    y = end.y - dy * lane;
  return [start, { x, y: start.y }, { x, y }, { x: end.x, y }, end];
}

export function visibleDistances(
  distance: Map<string, number>,
  nodes: Graph["nodes"],
) {
  const visible = new Map<string, number>();
  for (const [id, hops] of distance)
    if (Object.hasOwn(nodes, id)) visible.set(id, hops);
  return visible;
}

export function connectionLayout(
  distance: Map<string, number>,
  lines: Link[],
): Layout | undefined {
  const count = distance.size;
  if (!count || (count <= 250 && lines.length <= 500)) return;

  // Hiding cards can leave gaps and distances greater than the visible count.
  // Stable sorting preserves traversal order within each distance.
  const ordered = Array.from(distance).sort(([, a], [, b]) => a - b);
  const columns = Math.ceil(Math.sqrt(count));
  const pos: Layout["pos"] = Object.create(null);
  for (const [index, [id]] of ordered.entries()) {
    const row = Math.floor(index / columns);
    const col = index % columns;
    pos[id] = {
      x: margin + col * (width + gap),
      y: margin + row * (height + gap),
    };
  }
  return {
    w: 2 * margin + columns * (width + gap) - gap,
    h: 2 * margin + Math.ceil(count / columns) * (height + gap) - gap,
    pos,
    paths: lines.map(({ a, b }, i) =>
      pos[a] && pos[b] ? route(pos[a], pos[b], i) : [],
    ),
    frames: [],
  };
}
