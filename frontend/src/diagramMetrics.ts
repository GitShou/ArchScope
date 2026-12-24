import { bundleRoutes } from "./bundles";
import type { Pos } from "./editModel";
import type { Layout } from "./layout";
import type { Link } from "./model";
import { overlaps } from "./position";

type Segment = { start: Pos; end: Pos };

function side({ start, end }: Segment, p: Pos) {
  return Math.sign(
    (end.x - start.x) * (p.y - start.y) - (end.y - start.y) * (p.x - start.x),
  );
}

function crossings(layout: Layout, lines: Link[]) {
  // Same cutoff as improveRoutes. A skipped measurement must not read as zero.
  if (lines.length > 500) return null;
  const { branches } = bundleRoutes(layout, lines);
  const segments: Segment[] = [];
  let count = 0;
  const append = (path: Pos[]) => {
    for (let i = 1; i < path.length; i++) {
      const start = path[i - 1],
        end = path[i];
      if (start.x === end.x && start.y === end.y) continue;
      const segment = { start, end };
      for (const other of segments) {
        // Shared endpoints, bends and T junctions of a bundle are not crossings.
        if (
          side(segment, other.start) * side(segment, other.end) < 0 &&
          side(other, start) * side(other, end) < 0
        )
          count++;
      }
      segments.push(segment);
    }
  };
  for (let i = 0; i < lines.length; i++) {
    const branch = branches.get(i);
    const path = branch?.path ?? layout.paths[i];
    if (!path?.length) return null;
    append(path);
    if (branch?.trunk) {
      append(branch.trunk.rail);
      append(branch.trunk.arrow);
    }
  }
  return count;
}

/** Measure the actual positioned cards and rendered branches, not the proposed offsets. */
export function measureDiagram(layout: Layout, lines: Link[]) {
  const points = Object.values(layout.pos).sort((a, b) => a.x - b.x);
  let touching = 0;
  for (const [i, p] of points.entries()) {
    for (let j = i + 1; j < points.length && points[j].x - p.x < 200; j++)
      if (overlaps(p, points[j])) touching++;
  }
  return {
    cards: points.length,
    links: lines.length,
    crossings: crossings(layout, lines),
    overlaps: touching,
  };
}
