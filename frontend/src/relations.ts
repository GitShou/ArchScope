import type { Link } from "./main";
export function combine(lines: Link[], enabled: boolean) {
  if (!enabled) return lines;
  const groups = new Map<string, Link[]>();
  for (const l of lines) {
    const k = JSON.stringify([l.a, l.b, l.conditional]);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k)!.push(l);
  }
  return Array.from(groups.values(), (rows) => {
    const labels = [
      ...new Set(rows.map((r) => r.label.replace(/^条件付き /, ""))),
    ];
    labels.sort(
      (a, b) =>
        Number(["依存", "関連", "包含"].includes(a)) -
        Number(["依存", "関連", "包含"].includes(b)),
    );
    return {
      ...rows[0],
      label: (rows[0].conditional ? "条件付き " : "") + labels.join("・"),
      evidence:
        [...new Set(rows.map((r) => r.evidence).filter(Boolean))].join(" / ") ||
        undefined,
    };
  });
}
type Point = { x: number; y: number };
export function positioner(
  nodes: Point[],
  bound = Infinity,
  bottom = Infinity,
) {
  const boxes = nodes.map(({ x, y }) => ({ x, y, w: 200, h: 86 }));
  return (path: Point[], label: string) => {
    const w =
      16 +
      Array.from(label).reduce(
        (a, c) => a + (c.charCodeAt(0) > 127 ? 14 : 9),
        0,
      );
    const segments = path
      .slice(1)
      .map((b, i) => ({ a: path[i], b }))
      .sort((s, t) => Math.abs(t.b.x - t.a.x) - Math.abs(s.b.x - s.a.x));
    let best = { x: path[0]?.x ?? 0, y: path[0]?.y ?? 0 },
      score = Infinity;
    outer: for (const offsets of [
      [-9, 18, -28, 37],
      [-43, 51, -56, 68, -80, 90],
    ])
      for (const shift of [0, 15, -15, 30, -30, 45, -45, 60, -60, 75, -75])
        for (const { a, b } of segments)
          for (const t of [0.5, 0.33, 0.67])
            for (const d of offsets) {
              const x = Math.max(
                  w / 2,
                  Math.min(bound - w / 2, a.x + (b.x - a.x) * t + shift),
                ),
                y = Math.max(
                  16,
                  Math.min(bottom - 6, a.y + (b.y - a.y) * t + d),
                );
              let n = 0;
              for (const r of boxes)
                if (
                  x + w / 2 > r.x &&
                  x - w / 2 < r.x + r.w &&
                  y + 6 > r.y &&
                  y - 16 < r.y + r.h
                )
                  n++;
              if (n < score) {
                score = n;
                best = { x, y };
              }
              if (!n) break outer;
            }
    boxes.push({ x: best.x - w / 2, y: best.y - 16, w, h: 22 });
    return best;
  };
}
