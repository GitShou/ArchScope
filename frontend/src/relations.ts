import type { Graph, Link } from "./model";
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
      ...(rows.length > 1 && { parts: rows }),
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
  frames: (Point & { w: number })[] = [],
) {
  // Reserve titles as well as card bodies. A path may cross a frame header.
  const boxes = [
    ...nodes.map(({ x, y }) => ({ x, y, w: 200, h: 86 })),
    ...frames.map(({ x, y, w }) => ({ x, y, w, h: 32 })),
  ];
  const clamp = (v: number, min: number, max: number) =>
    Math.max(min, Math.min(max, v));
  return (path: Point[], label: string) => {
    const natural = Array.from(label).reduce(
      (a, c) => a + (c.charCodeAt(0) > 127 ? 14 : 9),
      0,
    );
    const segments = path
      .slice(1)
      .map((p, i) => ({
        x: (path[i].x + p.x) / 2,
        y: (path[i].y + p.y) / 2,
        span: Math.abs(path[i].x - p.x),
      }))
      .sort((a, b) => b.span - a.span);
    if (!segments.length)
      segments.push({ x: path[0]?.x ?? 0, y: path[0]?.y ?? 0, span: 0 });
    const width = Math.max(16, Math.min(bound, natural + 16));
    let best: Point | undefined;
    let distance = Infinity;
    function candidate(cx: number, cy: number, offset: number) {
      const y = clamp(cy + offset, 16, bottom - 6);
      if (Math.abs(y - cy) >= distance) return;
      const x = clamp(cx, width / 2, bound - width / 2);
      // Only inspect intervals on this row. Slide to a free side of the
      // obstruction instead of stepping through its interior pixel by pixel.
      const spans = boxes.filter((b) => b.y < y + 6 && b.y + b.h > y - 16);
      const open = (px: number) => {
        const d = Math.abs(px - cx) + Math.abs(y - cy);
        if (d < distance) {
          distance = d;
          best = { x: px, y };
        }
      };
      if (
        !spans.some((b) => x + width / 2 > b.x && x - width / 2 < b.x + b.w)
      ) {
        open(x);
        return;
      }
      let left = 0;
      for (const b of spans.sort((a, b) => a.x - b.x)) {
        if (b.x - left >= width)
          open(clamp(x, left + width / 2, b.x - width / 2));
        left = Math.max(left, b.x + b.w);
      }
      if (bound - left >= width) open(Math.max(x, left + width / 2));
    }
    for (const offset of [-9, 18, -32, 41, -55, 64, -78, 87, -101, 110]) {
      for (const p of segments) candidate(p.x, p.y, offset);
      if (distance <= Math.abs(offset)) break;
    }
    const first = segments[0];
    if (!best) {
      // Dense diagrams sometimes have no free strip beside a line. Only
      // rows at the edge of an occupied band can expose a new gap.
      const rows = new Set(boxes.flatMap((b) => [b.y - 6, b.y + b.h + 16]));
      for (const y of rows) candidate(first.x, first.y, y - first.y);
    }
    const { x, y } = best ?? {
      x: clamp(first.x, width / 2, bound - width / 2),
      y: clamp(first.y - 9, 16, bottom - 6),
    };
    boxes.push({ x: x - width / 2, y: y - 16, w: width, h: 22 });
    return {
      x,
      y,
      textLength: natural + 16 > width ? Math.max(1, width - 16) : undefined,
    };
  };
}

function transport(g: Graph, e: Graph["edges"][number]) {
  if (e.kind !== "TRAFFIC") return "";
  for (const id of [e.target_id, e.source_id]) {
    const p = g.nodes[id]?.expected;
    if (
      p?.Protocol &&
      /^(HTTPS?|TCP|UDP|TLS|TCP_UDP|GENEVE)$/i.test(p.Protocol)
    )
      return p.Protocol + (p.Port ? " / " + p.Port : "");
  }
  return "";
}
export function links(g: Graph, dep: boolean): Link[] {
  return [
    ...combine(
      g.edges
        .filter(
          (e) =>
            e.status !== "inactive" &&
            (dep ||
              (e.kind !== "DEPENDENCY" &&
                !(
                  e.kind === "CONTAINS" &&
                  g.nodes[e.source_id]?.type === "AWS::EC2::VPC"
                ))),
        )
        .map((e) => ({
          kind: e.kind,
          evidence: e.evidence_sites?.length
            ? e.evidence_sites
                .map((site) => site.template + ":" + (site.line || "?"))
                .join(" → ")
            : e.via
              ? e.via.join(" → ") + " 経由"
              : e.reference && g.references?.[e.reference]?.source
                ? g.references[e.reference].source?.template +
                  ":" +
                  (g.references[e.reference].source?.line || "?")
                : undefined,
          a: e.source_id,
          b: e.target_id,
          label:
            (e.status === "conditional" ? "条件付き " : "") +
            (e.via
              ? "転送"
              : transport(g, e) ||
                (
                  {
                    CONTAINS: "包含",
                    ASSOCIATION: "関連",
                    DEPENDENCY: "依存",
                    BOOTSTRAP: "起動時 " + (e.operation || ""),
                    CONFIG_REFERENCE: "設定参照 " + (e.operation || ""),
                    SERVICE_DNS: "サービスDNS",
                    INVOKE: "タスク呼び出し",
                    PROTECTS: "WAF 保護",
                    DEAD_LETTER: "失敗時の送信先",
                    APP_DEPLOYMENT: "配置候補",
                    APP_ENV: "環境変数",
                    APP_DATABASE: "DB 接続候補",
                    APP_HTTP: "HTTP 接続候補",
                    APP_WRAPPER: "呼び出し候補",
                    APP_REQUEST: "HTTP リクエスト候補",
                    APP_ROUTE: "API 転送候補",
                    APP_STORAGE: "データ操作候補",
                    APP_SDK: "AWS SDK 操作候補",
                    APP_CALL: "処理の呼び出し候補",
                    ROUTE: "経路 " + (e.operation || ""),
                    DNS: "名前解決",
                    SG_RULE: "SG 参照",
                    SELECTOR: "ラベル一致",
                    DECLARES: "コマンド定義",
                    NEEDS: "先行ジョブ",
                    ROLE: "ロール",
                    CHART: "チャート依存",
                  } as Record<string, string>
                )[e.kind] ||
                e.kind),
          conditional: e.status === "conditional",
        })),
      !!g.cfn,
    ),
    ...(g.inferred || [])
      .filter((o) => o.decision !== "rejected" && !o.review_edge)
      .map((o) => ({
        a: o.from,
        b: o.to,
        kind: "inferred",
        label: o.operation + " ?",
        sourceLocation: o.file + ":" + o.line,
        src:
          (o.decision === "approved" ? "承認済みの推定 " : "推定 ") +
          o.file +
          ":" +
          o.line,
        inferred: true,
      })),
    ...g.code_operations.map((o) => ({
      a: o.from,
      b: o.to,
      kind: "code",
      label: o.operation,
      src: o.source.file + ":" + o.source.operation_line,
    })),
  ].filter((e) => g.nodes[e.a] && g.nodes[e.b]);
}
