import type { Graph, Link } from "./model";
export const names = [
  "システム",
  "AWS",
  "ネットワーク",
  "アプリケーション",
  "データフロー",
  "外部接続",
  "IAM 関連",
  "監視",
  "CI/CD",
  "AWS 設定差分",
  "影響範囲",
];
const types: Record<number, RegExp> = {
  1: /^AWS::/,
  2: /^AWS::(EC2|ElasticLoadBalancing(?:V2)?|Route53|CloudFront|NetworkFirewall|WAFv2|GlobalAccelerator|DirectConnect)::/,
  3: /^CI::(Code|Endpoint|Kubernetes)::|^AWS::(Lambda|Serverless|ECS|EKS|ApiGateway(?:V2)?::|AppRunner|Scheduler|StepFunctions|Batch|ElasticBeanstalk|EC2::Instance)/,
  5: /^AWS::(CloudFront|Route53|ApiGateway(?:V2)?::|GlobalAccelerator|DirectConnect|EC2::(InternetGateway|VPNConnection|VPCPeeringConnection))|^External::|^CI::Endpoint::(HTTP|DB)/,
  6: /^AWS::(IAM|SSO|IdentityStore)::/,
  7: /^AWS::(CloudWatch|Logs|XRay|CloudTrail|Config|Grafana|APS|ApplicationInsights|Synthetics)::/,
  8: /^AWS::(CodePipeline|CodeBuild|CodeDeploy|CodeCommit|CodeStar|ECR)::|^CI::(?!Code::|Endpoint::|Kubernetes::)/,
};
export function visible(
  g: Graph,
  lines: Link[],
  view: number,
  selected: string,
) {
  if (view === 0) {
    return {
      nodes: g.nodes,
      lines: lines.filter((x) => g.nodes[x.a] && g.nodes[x.b]),
    };
  }
  const keep = new Set<string>();
  if (view === 4) {
    lines = lines.filter(
      (x) =>
        x.src ||
        x.kind?.startsWith("APP_") ||
        x.parts?.some((p) => p.kind?.startsWith("APP_")) ||
        /^(条件付き )?(起動時|タスク呼び出し|配置候補|環境変数|DB 接続候補|HTTP 接続候補|DATA_ACCESS|TRAFFIC|EVENT|TRIGGER|PUBLISH|HTTP|TCP|UDP|TLS|DB|SQL|サービスDNS|ラベル一致)/.test(
          x.label,
        ),
    );
    for (const x of lines) {
      keep.add(x.a);
      keep.add(x.b);
    }
  } else if (view === 9) {
    for (const c of g.comparison || [])
      if (
        ["changed", "not_found"].includes(c.status) ||
        c.instances?.some((i) => i.status === "changed")
      )
        keep.add(c.node);
  } else if (view === 10) {
    // A default traversal root keeps the impact view usable without selecting a card.
    const firstOperation = g.code_operations?.[0]?.from;
    const root = g.nodes[selected]
      ? selected
      : firstOperation && g.nodes[firstOperation]
        ? firstOperation
        : (Object.values(g.nodes).find((n) => n.state !== "false")?.id ??
          Object.keys(g.nodes)[0]);
    if (root) keep.add(root);
    for (const direction of ["a", "b"] as const) {
      const next = new Map<string, string[]>();
      for (const x of lines) {
        const key = x[direction];
        if (!next.has(key)) next.set(key, []);
        next.get(key)!.push(x[direction === "a" ? "b" : "a"]);
      }
      const reached = new Set(root ? [root] : []);
      for (const id of reached)
        for (const dest of next.get(id) || []) {
          reached.add(dest);
          keep.add(dest);
        }
    }
  } else {
    for (const n of Object.values(g.nodes))
      if (types[view]?.test(n.type)) keep.add(n.id);
  }
  if ([3, 5, 6, 7, 8, 9].includes(view)) {
    const seeds = new Set(keep);
    for (const x of lines)
      if (seeds.has(x.a) || seeds.has(x.b)) {
        keep.add(x.a);
        keep.add(x.b);
      }
  }
  const nodes = Object.fromEntries(
    Object.entries(g.nodes).filter(([id]) => keep.has(id)),
  );
  return { nodes, lines: lines.filter((x) => nodes[x.a] && nodes[x.b]) };
}

export function matching(
  input: { nodes: Graph["nodes"]; lines: Link[] },
  query: string,
  nearby = false,
  matchesSelection?: ((node: Graph["nodes"][string]) => boolean) & {
    allowsService?: (node: Graph["nodes"][string]) => boolean;
  },
) {
  const q = query.trim().toLowerCase();
  const active = !!q || !!matchesSelection;
  if (!active) return input;
  const entries = Object.values(input.nodes).filter(
    (n) =>
      (!matchesSelection || matchesSelection(n)) &&
      (!q ||
        [
          n.logical_id,
          n.type,
          n.annotation?.label,
          n.repository,
          n.source?.template,
        ].some((v) => v?.toLowerCase().includes(q))),
  );
  if (nearby) {
    const matches = new Set(entries.map((n) => n.id));
    const neighbors = new Set<string>();
    for (const { a, b } of input.lines) {
      if (matches.has(a) && !matches.has(b)) neighbors.add(b);
      if (matches.has(b) && !matches.has(a)) neighbors.add(a);
    }
    for (const id of neighbors)
      if (
        input.nodes[id] &&
        matchesSelection?.allowsService?.(input.nodes[id]) !== false
      )
        entries.push(input.nodes[id]);
  }
  const nodes = Object.fromEntries(entries.map((n) => [n.id, n]));
  return {
    nodes,
    lines: input.lines.filter((x) => nodes[x.a] && nodes[x.b]),
  };
}

export function overview(...args: Parameters<typeof matching>) {
  return aggregateOverview(matching(...args));
}

export function aggregateOverview(input: {
  nodes: Graph["nodes"];
  lines: Link[];
  members?: Record<string, string[]>;
}) {
  const entries = Object.values(input.nodes);
  if (entries.length <= 250)
    return { ...input, total: entries.length, summary: false };
  let total = 0;
  const nodes: Graph["nodes"] = {};
  const ids = new Map<string, string>();
  const keys = new Set<string>();
  const members: Record<string, string[]> = {};
  for (const n of entries) {
    const split = n.type.split("::");
    const key =
      split[0] === "AWS" || split[0] === "Summary"
        ? split[1] || "AWS"
        : split[0] === "CI"
          ? split[1]
          : "その他";
    const category = keys.has(key) || keys.size < 48 ? key : "その他";
    const id = "aggregate:" + category;
    keys.add(category);
    ids.set(n.id, id);
    // An oversized Lv.1 view is already grouped. Count original resources.
    const children = input.members?.[n.id] ?? [n.id];
    total += children.length;
    const bucket = (members[id] ??= []);
    for (const child of children) bucket.push(child);
    if (!nodes[id])
      nodes[id] = {
        id,
        logical_id: category,
        type: "Summary::" + category + "::集約",
        source: { template: "サービス集約" },
      };
  }
  for (const n of Object.values(nodes))
    n.logical_id += " ・ " + members[n.id].length + " 件";
  const edges = new Map<string, Link>();
  const totals = new Map<string, number>();
  for (const x of input.lines) {
    const a = ids.get(x.a),
      b = ids.get(x.b);
    if (!a || !b || a === b) continue;
    const key = a + "/" + b;
    totals.set(key, (totals.get(key) || 0) + 1);
    if (!edges.has(key)) edges.set(key, { a, b, label: "" });
    const item = edges.get(key)!;
    if (x.conditional) item.conditional = true;
    if (x.inferred) item.inferred = true;
  }
  const lines = Array.from(edges, ([key, x]) => ({
    ...x,
    label:
      totals.get(key) +
      " 件" +
      (x.conditional ? " 条件含む" : "") +
      (x.inferred ? " 推定含む" : ""),
  }));
  return { nodes, lines, total, summary: true, members };
}
