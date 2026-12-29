import type { Layout } from "./layout";
import type { Link } from "./model";
import type { Pos } from "./editModel";

function clampToFrame(base: Layout, id: string, p: Pos) {
  const orig = base.pos[id];
  const frame = base.frames
    .filter(
      (f) =>
        orig.x >= f.x &&
        orig.y >= f.y &&
        orig.x + 200 <= f.x + f.w &&
        orig.y + 86 <= f.y + f.h,
    )
    .at(-1);
  const x = Math.min(
    Math.max(frame?.x || 0, p.x),
    (frame ? frame.x + frame.w : base.w) - 200,
  );
  const y = Math.min(
    Math.max(frame ? frame.y + 28 : 0, p.y),
    (frame ? frame.y + frame.h : base.h) - 86,
  );
  return { x, y };
}

export function overlaps(a: Pos, b: Pos) {
  return Math.abs(a.x - b.x) < 200 && Math.abs(a.y - b.y) < 86;
}

// Clamp to the original frame, but test collisions against the displayed cards.
export function pinAt(
  base: Layout,
  rendered: Pick<Layout, "pos">,
  id: string,
  p: Pos,
) {
  if (!Object.hasOwn(base.pos, id)) return;
  const next = clampToFrame(base, id, p);
  if (
    !Object.entries(rendered.pos).some(
      ([k, v]) => k !== id && overlaps(v, next),
    )
  )
    return next;
}

// A selection may move into its own vacated slots. Limit the common offset to
// every original frame before testing the occupied slots of unselected cards.
export function pinSelectionAt(
  base: Layout,
  rendered: Pick<Layout, "pos"> & { revertedPins?: string[] },
  ids: string[],
  anchor: string,
  target: Pos,
  visible?: { nodes: Record<string, unknown>; pins: Record<string, Pos> },
) {
  const moving = new Set(ids);
  const origin = rendered.pos[anchor];
  if (!origin || !moving.has(anchor)) return;
  let dx = target.x - origin.x,
    dy = target.y - origin.y;
  if (!Number.isFinite(dx) || !Number.isFinite(dy)) return;
  for (const id of moving) {
    if (
      (visible && !Object.hasOwn(visible.nodes, id)) ||
      !Object.hasOwn(base.pos, id) ||
      !Object.hasOwn(rendered.pos, id)
    )
      return;
    const p = rendered.pos[id];
    const bounded = clampToFrame(base, id, { x: p.x + dx, y: p.y + dy });
    dx = bounded.x - p.x;
    dy = bounded.y - p.y;
  }
  if (!dx && !dy) return;
  const pins: Record<string, Pos> = {};
  // Reapplying a rejected pin after its obstacle moved could displace an
  // unselected card or split the moving set. Keep its visible position.
  let hiddenRejection = false;
  for (const id of rendered.revertedPins ?? []) {
    if (visible && !Object.hasOwn(visible.nodes, id)) hiddenRejection = true;
    else if (!moving.has(id)) pins[id] = rendered.pos[id];
  }
  const others = Object.entries(rendered.pos).filter(([id]) => !moving.has(id));
  for (const id of moving) {
    const p = rendered.pos[id];
    const next = { x: p.x + dx, y: p.y + dy };
    if (others.some(([, point]) => overlaps(point, next))) return;
    pins[id] = next;
  }
  if (visible && hiddenRejection) {
    // Never rewrite an invisible pin. Reject a move that would reactivate
    // that pin or displace another card when the full diagram is restored.
    const result = position({ ...base, paths: [] }, [], {
      ...visible.pins,
      ...pins,
    })!;
    for (const [id, original] of Object.entries(rendered.pos)) {
      const expected = pins[id] ?? original;
      if (result.pos[id].x !== expected.x || result.pos[id].y !== expected.y)
        return;
    }
  }
  return pins;
}

export function position(
  base: Layout | undefined,
  lines: Link[],
  pins: Record<string, Pos>,
) {
  if (!base) return;
  if (!Object.keys(pins).length) return base;
  const pos = { ...base.pos };
  // Reserve destinations together so cards can exchange their original slots.
  const occupied = Object.keys(pos).filter((id) => !Object.hasOwn(pins, id));
  const reverted: string[] = [];
  for (const [id, p] of Object.entries(pins)) {
    if (!Object.hasOwn(pos, id)) continue;
    const next = clampToFrame(base, id, p);
    if (occupied.some((other) => overlaps(pos[other], next))) {
      reverted.push(id);
    } else {
      pos[id] = next;
      occupied.push(id);
    }
  }
  // A rejected move restores its old slot, potentially blocking another move.
  for (const id of reverted) {
    for (const other of occupied) {
      if (pos[other] !== base.pos[other] && overlaps(pos[other], pos[id])) {
        pos[other] = base.pos[other];
        reverted.push(other);
      }
    }
  }
  const paths = base.paths.map((path, i) => {
    const link = lines[i];
    if (!link) return path;
    const a = pos[link.a],
      b = pos[link.b];
    if (!a || !b || (a === base.pos[link.a] && b === base.pos[link.b]))
      return path;
    if (Math.abs(a.x - b.x) >= 200) {
      const x = a.x + (a.x < b.x ? 200 : 0),
        z = b.x + (a.x < b.x ? 0 : 200);
      return [
        { x, y: a.y + 43 },
        { x: (x + z) / 2, y: a.y + 43 },
        { x: (x + z) / 2, y: b.y + 43 },
        { x: z, y: b.y + 43 },
      ];
    }
    const y = a.y + (a.y < b.y ? 86 : 0),
      z = b.y + (a.y < b.y ? 0 : 86);
    return [
      { x: a.x + 100, y },
      { x: a.x + 100, y: (y + z) / 2 },
      { x: b.x + 100, y: (y + z) / 2 },
      { x: b.x + 100, y: z },
    ];
  });
  return { ...base, pos, paths, revertedPins: reverted };
}
