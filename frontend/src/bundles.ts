import type { Layout } from "./layout";
import type { Link } from "./model";

type Point = Layout["pos"][string];
type Box = Point & { w: number; h: number };
type Branch = {
  path: Point[];
  trunk?: { rail: Point[]; arrow: Point[]; count: number };
};
type Entry = { index: number; source: string; start: Point };
const width = 200,
  height = 86;

function intersects(a: Box, b: Box) {
  return (
    a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
  );
}

// Outlines describe the visible sources, never a new network or a drag constraint.
function outline(layout: Layout, sources: string[], outlines: Box[]) {
  const runs = new Map<string | undefined, string[]>();
  for (const id of sources) {
    const p = layout.pos[id];
    const frame = layout.frames
      .filter(
        (f) =>
          p.x >= f.x &&
          p.y >= f.y &&
          p.x + width <= f.x + f.w &&
          p.y + height <= f.y + f.h,
      )
      .at(-1);
    if (!runs.has(frame?.id)) runs.set(frame?.id, []);
    runs.get(frame?.id)!.push(id);
  }
  for (const ids of runs.values()) {
    if (ids.length < 2) continue;
    const members = new Set(ids);
    const xs = ids.map((id) => layout.pos[id].x),
      ys = ids.map((id) => layout.pos[id].y);
    const box = {
      x: Math.min(...xs) - 8,
      y: Math.min(...ys) - 8,
      w: Math.max(...xs) - Math.min(...xs) + width + 16,
      h: Math.max(...ys) - Math.min(...ys) + height + 16,
    };
    if (outlines.some((other) => intersects(box, other))) continue;
    if (
      Object.entries(layout.pos).some(
        ([id, p]) =>
          !members.has(id) && intersects(box, { ...p, w: width, h: height }),
      )
    )
      continue;
    if (
      layout.frames.some(
        (f) =>
          intersects(box, f) &&
          (f.x > box.x ||
            f.y > box.y ||
            f.x + f.w < box.x + box.w ||
            f.y + f.h < box.y + box.h),
      )
    )
      continue;
    outlines.push(box);
  }
}

export function bundleRoutes(
  layout: Layout,
  lines: Link[],
  selected?: string,
  skipBundling = false,
) {
  const branches = new Map<number, Branch>();
  const sources = new Set<string>();
  const targets = new Set<string>();
  const outlines: Box[] = [];
  const incoming = new Map<string, number[]>();
  lines.forEach(({ a, b }, i) => {
    if (a === b || !layout.pos[a] || !layout.pos[b] || !layout.paths[i]) return;
    // Bundling is independent of selection. Only highlight incident edges.
    if (selected && (a === selected || b === selected)) {
      sources.add(a);
      targets.add(b);
    }
    if (skipBundling) return;
    if (!incoming.has(b)) incoming.set(b, []);
    incoming.get(b)!.push(i);
  });
  const outlets = new Map<string, number>();
  const rails: {
    vertical: boolean;
    coordinate: number;
    low: number;
    high: number;
  }[] = [];
  for (const [target, indices] of incoming) {
    if (new Set(indices.map((i) => lines[i].a)).size < 3) continue;
    const dest = layout.pos[target];
    const groups = new Map<
      string,
      { vertical: boolean; sign: number; entries: Entry[] }
    >();
    for (const index of indices) {
      const line = lines[index],
        p = layout.pos[line.a];
      const dx = dest.x - p.x,
        dy = dest.y - p.y;
      const vertical = Math.abs(dx) < width + 32;
      if (vertical && Math.abs(dy) < height + 32) continue;
      const sign = Math.sign(vertical ? dy : dx);
      const key = JSON.stringify([
        vertical,
        sign,
        line.label,
        line.kind,
        !!line.conditional,
        !!line.inferred,
        !!line.src,
      ]);
      if (!groups.has(key)) groups.set(key, { vertical, sign, entries: [] });
      const start = vertical
        ? { x: sign * (p.y + height / 2) + height / 2, y: p.x + width / 2 }
        : { x: sign * (p.x + width / 2) + width / 2, y: p.y + height / 2 };
      groups.get(key)!.entries.push({ index, source: line.a, start });
    }
    const ports = new Map<number, number>();
    // In local coordinates +x always points toward the destination.
    for (const { vertical, sign, entries } of groups.values()) {
      if (new Set(entries.map((e) => e.source)).size < 2) continue;
      const point = (x: number, y: number) =>
        vertical ? { x: y, y: sign * x } : { x: sign * x, y };
      const side = sign * (vertical ? 2 : 1),
        slot = ports.get(side) ?? 0;
      const offsets = [0, -14, 14, -28, 28];
      const offset = offsets[slot];
      if (offset === undefined) continue;
      const outlet = (source: string) => JSON.stringify([source, side]);
      for (const { source, start } of entries) {
        const used = outlets.get(outlet(source)) ?? 0;
        start.y += offsets[used % offsets.length];
      }
      const end = vertical
        ? {
            x: sign * (dest.y + height / 2) - height / 2,
            y: dest.x + width / 2 + offset,
          }
        : {
            x: sign * (dest.x + width / 2) - width / 2,
            y: dest.y + height / 2 + offset,
          };
      const gap = end.x - Math.max(...entries.map((e) => e.start.x));
      const boxes = Object.entries(layout.pos)
        .filter(([id]) => id !== target)
        .map(([id, p]) => ({
          id,
          x: vertical ? p.y : p.x,
          y: vertical ? p.x : p.y,
          w: vertical ? height : width,
          h: vertical ? width : height,
        }));
      for (const b of boxes) if (sign < 0) b.x = -b.x - b.w;
      // Try alternate channels if another card blocks a branch or the common section.
      let best: Entry[] = [];
      let bestCount = 0;
      let crossings = Infinity;
      let rail = 0;
      const related = new Set(entries.map((e) => e.index));
      // Compare channels in the same coordinates as the incoming branches.
      // Exclude the paths which will be replaced by this bundle.
      // Keep bundling large graphs, but skip the per-channel crossing score
      // past the same cutoff as improveRoutes.
      const others =
        lines.length > 500
          ? []
          : layout.paths.flatMap((path, index) =>
              related.has(index)
                ? []
                : path.slice(1).map((to, i) => {
                    const from = path[i];
                    const x1 = sign * (vertical ? from.y : from.x),
                      x2 = sign * (vertical ? to.y : to.x);
                    const y1 = vertical ? from.x : from.y,
                      y2 = vertical ? to.x : to.y;
                    return {
                      x: Math.min(x1, x2),
                      u: Math.max(x1, x2),
                      y: Math.min(y1, y2),
                      v: Math.max(y1, y2),
                    };
                  }),
            );
      for (const distance of new Set([
        Math.min(104, gap * 0.62),
        gap * 0.4,
        gap * 0.8,
        18,
      ])) {
        const x = end.x - distance;
        if (
          boxes.some(
            (b) =>
              b.x + b.w + 4 > x &&
              b.x < end.x &&
              b.y - 4 < end.y &&
              b.y + b.h + 4 > end.y,
          )
        )
          continue;
        let low = -Infinity,
          high = Infinity;
        for (const b of boxes) {
          if (b.x - 4 > x || b.x + b.w + 4 < x) continue;
          if (b.y > end.y) high = Math.min(high, b.y - 4);
          else low = Math.max(low, b.y + b.h + 4);
        }
        const usable = entries.filter(
          ({ source, start }) =>
            start.y > low &&
            start.y < high &&
            !boxes.some(
              (b) =>
                b.id !== source &&
                b.x < x &&
                b.x + b.w > start.x &&
                b.y - 4 < start.y &&
                b.y + b.h + 4 > start.y,
            ),
        );
        const count = new Set(usable.map((entry) => entry.source)).size;
        if (count < 2 || count < bestCount) continue;
        const ys = [end.y, ...usable.map((e) => e.start.y)];
        const minY = Math.min(...ys),
          maxY = Math.max(...ys);
        if (
          rails.some(
            (r) =>
              r.vertical === vertical &&
              Math.abs(r.coordinate - sign * x) < 8 &&
              r.low <= maxY &&
              r.high >= minY,
          )
        )
          continue;
        let hits = 0;
        for (const line of others) {
          if (line.x === line.u) {
            if (
              line.x > x &&
              line.x < end.x &&
              line.y < end.y &&
              line.v > end.y
            )
              hits++;
            if (line.x < x)
              for (const { start } of usable)
                if (line.x > start.x && line.y < start.y && line.v > start.y)
                  hits++;
          } else if (
            line.y === line.v &&
            line.x < x &&
            x < line.u &&
            minY < line.y &&
            line.y < maxY
          )
            hits++;
        }
        if (count === bestCount && hits >= crossings) continue;
        bestCount = count;
        crossings = hits;
        best = usable;
        rail = x;
        if (best.length === entries.length && !crossings) break;
      }
      const members = [...new Set(best.map((e) => e.source))];
      if (members.length < 2) continue;
      const ys = [end.y, ...best.map((e) => e.start.y)],
        low = Math.min(...ys),
        high = Math.max(...ys);
      rails.push({ vertical, coordinate: sign * rail, low, high });
      ports.set(side, slot + 1);
      for (const id of members) {
        const key = outlet(id);
        outlets.set(key, (outlets.get(key) ?? 0) + 1);
      }
      for (const { index, start } of best) {
        branches.set(index, {
          path: [point(start.x, start.y), point(rail, start.y)],
        });
      }
      branches.get(best[0].index)!.trunk = {
        rail: [point(rail, low), point(rail, high)],
        arrow: [point(rail, end.y), point(end.x, end.y)],
        count: members.length,
      };
      if (target === selected) outline(layout, members, outlines);
    }
  }
  return { branches, sources, targets, outlines };
}
