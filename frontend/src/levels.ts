import type { Graph, Link } from "./model";
import type { Layout } from "./layout";
type Data = { nodes: Graph["nodes"]; lines: Link[] };
type Item = Data["nodes"][string];
export const levels = ["概要", "論理構成", "物理構成", "全リソース"];
export const sharedLevels = [
  "用途別",
  "サービス別",
  "同種・接続先別",
  "共有全件",
];
const roles = [
  "外部",
  "配信・DNS",
  "入口",
  "処理",
  "メッセージ",
  "データ",
  "ネットワーク",
  "その他",
];
const rawTypes: Record<string, string> = {
  aws_mq_broker: "MQ",
  aws_apprunner_service: "AppRunner",
  helm_release: "Helm",
  kubectl_manifest: "Kubernetes",
  aws_opensearch_domain: "OpenSearchService",
  aws_elasticsearch_domain: "OpenSearchService",
  aws_lb: "ELB",
  aws_lb_target_group: "ELB",
  aws_lb_listener: "ELB",
  aws_db_instance: "RDS",
  aws_rds_cluster: "RDS",
  aws_elasticache_cluster: "ElastiCache",
  aws_docdb_cluster: "DocDB",
  aws_ecs_service: "ECS",
  aws_eks_cluster: "EKS",
};
function role(t: string) {
  if (Object.hasOwn(rawTypes, t))
    return role("AWS::" + rawTypes[t] + "::Resource");
  const [, s, k] = t.split("::");
  if (s === "Endpoint" && ["SQL", "DB"].includes(k)) return 5;
  if (/^(External|Manual|CI::Endpoint)::/.test(t)) return 0;
  if (["Route53", "CloudFront", "GlobalAccelerator"].includes(s)) return 1;
  if (
    /^(ELB|ElasticLoadBalancing(?:V2)?|ApiGateway(?:V2)?|AppSync|Cognito|WAFv2)$/.test(
      s,
    )
  )
    return 2;
  if (/^(SQS|SNS|MQ|Events|Kinesis|MSK|Scheduler|EventBridge)$/.test(s))
    return 4;
  if (
    /^(RDS|DocDB|ElastiCache|DynamoDB|S3|EFS|FSx|OpenSearchService|OpenSearchServerless|Redshift|MemoryDB|Neptune|SSM|SecretsManager)$/.test(
      s,
    )
  )
    return 5;
  if (s === "EC2" && !["Instance", "LaunchTemplate"].includes(k)) return 6;
  if (
    /^(Helm|Code|AutoScaling|EC2|ECS|EKS|Lambda|Serverless|StepFunctions|AppRunner|Batch|ElasticBeanstalk|Kubernetes)$/.test(
      s,
    )
  )
    return 3;
  return 7;
}
export { role as resourceTier };
function logical(n: Item) {
  if (!n.type.startsWith("AWS::")) return role(n.type) !== 7;
  if (role(n.type) >= 6) return false;
  return (
    !/::(.*Policy|.*GroupIngress|.*SubnetGroup|.*ParameterGroup|.*OptionGroup|.*Attachment|Subscription|MountTarget|Permission|Version|Alias|EventSourceMapping|LaunchConfiguration|LaunchTemplate|ListenerRule|TaskDefinition|.*Client|.*Mapping|Parameter|Secret)$/.test(
      n.type,
    ) || !!n.bootstrap
  );
}
function physical(n: Item) {
  return (
    logical(n) ||
    /^aws_(security_group|vpc|subnet|route|apprunner_vpc|eks_addon|service_discovery|nat_gateway|internet_gateway)/.test(
      n.type,
    ) ||
    /^AWS::(EC2|AutoScaling|ElasticLoadBalancing(?:V2)?|EFS|RDS|DocDB|ElastiCache|ECS|EKS|NetworkFirewall|DirectConnect|TransitGateway)::/.test(
      n.type,
    )
  );
}
function service(n: Item) {
  const [prefix, s, k] = n.type.split("::");
  if (prefix === "CI" && s === "Endpoint") return k;
  if (Object.hasOwn(rawTypes, n.type)) return rawTypes[n.type];
  if (s === "EC2" && role(n.type) === 6) return k;
  if (s === "EC2" && k === "LaunchTemplate") return "AutoScaling";
  return prefix === "External" ? "外部" : s || prefix;
}
export function detail(input: Data, level: number, directSearch = false) {
  const members: Record<string, string[]> = {};
  if (level === 4) return { ...input, members };
  const all = Object.values(input.nodes);
  let items = all;
  if (level < 4 && !directSearch) {
    const infra = all.filter(physical);
    const core = all.filter(logical);
    items = level < 3 && core.length ? core : infra.length ? infra : all;
  }
  const nodes: Data["nodes"] = {};
  const map = new Map<string, string>();
  for (const n of items) {
    if (level !== 1) {
      nodes[n.id] = n;
      map.set(n.id, n.id);
      continue;
    }
    const name = service(n);
    const key = JSON.stringify([
      n.repository,
      n.stack_id?.split("/")[0],
      n.manualGroup,
      name,
      role(n.type),
      n.state === "false",
      /^(External|Manual)::/.test(n.type) ? n.id : null,
    ]);
    const id = "summary:" + key;
    map.set(n.id, id);
    if (!nodes[id]) {
      members[id] = [];
      nodes[id] = {
        id,
        type: "Summary::" + name + "::" + roles[role(n.type)],
        logical_id: name.startsWith("ElasticLoadBalancing") ? "ELB" : name,
        repository: n.repository,
        source: { template: "サービス集約" },
      };
    }
    members[id].push(n.id);
  }
  if (level !== 1)
    return {
      nodes,
      lines: input.lines.filter((l) => nodes[l.a] && nodes[l.b]),
      members,
    };
  const copies = new Map<string, number>();
  for (const n of Object.values(nodes))
    copies.set(n.logical_id, (copies.get(n.logical_id) || 0) + 1);
  const index = new Map<string, number>();
  for (const n of Object.values(nodes)) {
    const ids = members[n.id],
      first = input.nodes[ids[0]];
    if (/^(External|Manual)::/.test(first.type)) {
      // The summary type no longer identifies a user-entered name at export.
      n.manualOrigin = first.type.startsWith("External::")
        ? "External"
        : "Manual";
      n.logical_id = first.logical_id;
    }
    if ((copies.get(n.logical_id) || 0) > 1) {
      const seq = (index.get(n.logical_id) || 0) + 1;
      index.set(n.logical_id, seq);
      n.logical_id += " #" + seq;
    }
    n.logical_id += " × " + ids.length;
    if (first.state === "false") n.logical_id += " (無効)";
    else if (ids.some((id) => input.nodes[id].state === "unknown"))
      n.logical_id += " ?";
  }
  return { nodes, lines: aggregateLines(input.lines, map), members };
}

function aggregateLines(lines: Link[], map: Map<string, string>) {
  const buckets = new Map<string, Link>();
  for (const l of lines) {
    const a = map.get(l.a),
      b = map.get(l.b);
    if (!a || !b || a === b) continue;
    const key = JSON.stringify([a, b, l.label, !!l.conditional, !!l.inferred]);
    if (!buckets.has(key))
      buckets.set(key, {
        a,
        b,
        label: l.label,
        conditional: l.conditional,
        inferred: l.inferred,
      });
  }
  return [...buckets.values()];
}

// Aggregate only fields a recipient can already see. In particular, an
// anonymous service category cannot recover a VPC, stack or repository.
export function sharedDetail(input: Data, level: number) {
  const members: Record<string, string[]> = {};
  if (level === 4) return { ...input, members };
  const peers = new Map<string, string[]>();
  if (level === 3) {
    for (const id of Object.keys(input.nodes)) peers.set(id, []);
    for (const line of input.lines) {
      const mark = [line.label, !!line.conditional, !!line.inferred];
      peers.get(line.a)?.push(JSON.stringify(["out", line.b, ...mark]));
      peers.get(line.b)?.push(JSON.stringify(["in", line.a, ...mark]));
    }
  }
  const groups = new Map<string, string>();
  const map = new Map<string, string>();
  const nodes: Data["nodes"] = {};
  const counts = new Map<string, number>();
  for (const n of Object.values(input.nodes)) {
    const category = service(n);
    // EC2 may represent a compute resource or network settings. A
    // service-only preview does not distinguish these two cases.
    const purpose =
      roles[
        n.type.includes("::")
          ? role(n.type)
          : /^(External|Manual)$/.test(n.type)
            ? 0
            : n.type === "EC2"
              ? 7
              : role("AWS::" + n.type + "::Resource")
      ];
    const name = level === 1 ? purpose : category;
    const key = JSON.stringify([
      name,
      level === 3 ? n.type : null,
      peers.get(n.id)?.sort(),
    ]);
    let id = groups.get(key);
    if (!id) {
      id = "summary:shared-" + level + "-" + (groups.size + 1);
      groups.set(key, id);
      members[id] = [];
      const seq = (counts.get(name) ?? 0) + 1;
      counts.set(name, seq);
      nodes[id] = {
        id,
        type: "Summary::" + name + "::" + purpose,
        logical_id: name + (seq > 1 ? " #" + seq : ""),
        source: { template: "共有範囲内の集約" },
      };
    }
    map.set(n.id, id);
    members[id].push(n.id);
  }
  for (const n of Object.values(nodes))
    n.logical_id += " × " + members[n.id].length;
  return { nodes, lines: aggregateLines(input.lines, map), members };
}

export function tiers(nodes: Data["nodes"]) {
  return Object.fromEntries(
    Object.values(nodes).map((n) => [
      n.id,
      n.type.startsWith("Summary::")
        ? roles.indexOf(n.type.split("::")[2])
        : role(n.type),
    ]),
  );
}

// Align functional tiers; use the existing ELK router for larger or denser diagrams.
export function layered(
  columns: Record<string, number>,
  lines: Link[],
  titles: string[] = roles,
): Layout | undefined {
  const keys = [...new Set(Object.values(columns))].sort((a, b) => a - b);
  const cols = keys.map((k) =>
    Object.keys(columns)
      .filter((id) => columns[id] === k)
      .sort(),
  );
  const rows = Math.max(...cols.map((c) => c.length));
  if (keys.length < 2 || rows > 8 || lines.length > 42) return;
  const neighbors = new Map<string, string[]>();
  for (const { a, b } of lines) {
    for (const [i, j] of [
      [a, b],
      [b, a],
    ]) {
      if (!neighbors.has(i)) neighbors.set(i, []);
      neighbors.get(i)!.push(j);
    }
  }
  const order = new Map<string, number>();
  for (const col of cols) {
    const rank = (i: string) => {
      const ranks = (neighbors.get(i) || []).flatMap((id) =>
        order.has(id) ? [order.get(id)!] : [],
      );
      return ranks.length
        ? ranks.reduce((x, y) => x + y, 0) / ranks.length
        : Infinity;
    };
    col.sort((a, b) => rank(a) - rank(b));
    col.forEach((id, i) => order.set(id, i));
  }
  const pos: Layout["pos"] = {},
    frames: Layout["frames"] = [];
  const step = 348,
    height = rows * 154 + 32;
  cols.forEach((col, i) => {
    const x = i * step + 48;
    frames.push({
      id: "tier" + i,
      x,
      y: 12,
      w: 248,
      h: height,
      kind: "Layer",
      label: titles[keys[i]],
    });
    col.forEach((id, j) => {
      pos[id] = { x: x + 24, y: 66 + 154 * j };
    });
  });
  function route() {
    const tracks = new Map<number, number>();
    const ports = new Map<string, number>();
    function port(id: string, side: number) {
      const key = id + ":" + side;
      const i = ports.get(key) || 0;
      ports.set(key, i + 1);
      return pos[id].y + 43 + [0, -12, 12, -24, 24, -33, 33][i % 7];
    }
    const paths = lines.map(({ a, b }, i) => {
      const p = pos[a],
        q = pos[b],
        dx = q.x - p.x;
      const dir = dx < 0 ? -1 : 1;
      const start = { x: p.x + (dir > 0 ? 200 : 0), y: port(a, dir) };
      const end = {
        x: q.x + (dx > 0 ? 0 : 200),
        y: port(b, dx === 0 ? dir : -dir),
      };
      const x = start.x + dir * (30 + (i % 5) * 7);
      if (Math.abs(dx) <= step)
        return [start, { x, y: start.y }, { x, y: end.y }, end];
      const row = Math.max(p.y, q.y);
      const n = tracks.get(row) || 0;
      tracks.set(row, n + 1);
      const y = row + 100 + (n % 5) * 8,
        z = end.x - dir * (30 + (i % 5) * 7);
      return [
        start,
        { x, y: start.y },
        { x, y },
        { x: z, y },
        { x: z, y: end.y },
        end,
      ];
    });
    return paths;
  }
  let paths = route(),
    score = quality(paths);
  for (let pass = 0; pass < 3; pass++) {
    let improved = false;
    for (const col of cols)
      for (let i = 0; i + 1 < col.length; i++) {
        const a = col[i],
          b = col[i + 1];
        [pos[a], pos[b]] = [pos[b], pos[a]];
        const next = route(),
          value = quality(next);
        if (value < score) {
          paths = next;
          score = value;
          improved = true;
          [col[i], col[i + 1]] = [b, a];
        } else [pos[a], pos[b]] = [pos[b], pos[a]];
      }
    if (!improved) break;
  }
  return { pos, frames, paths, w: cols.length * step + 4, h: height + 70 };
}

// Prefer fewer perpendicular crossings, then shorter lines.
export function quality(paths: Layout["paths"]) {
  const segments = paths.flatMap((path, id) =>
    path.slice(1).map((b, i) => {
      const a = path[i];
      return {
        id,
        x: Math.min(a.x, b.x),
        y: Math.min(a.y, b.y),
        u: Math.max(a.x, b.x),
        v: Math.max(a.y, b.y),
      };
    }),
  );
  let cost = 0;
  for (const a of segments) {
    cost += a.u - a.x + a.v - a.y;
    if (a.x !== a.u) continue;
    for (const b of segments)
      if (
        a.id !== b.id &&
        b.y === b.v &&
        a.x > b.x &&
        a.x < b.u &&
        b.y > a.y &&
        b.y < a.v
      )
        cost += 1000000;
  }
  return cost;
}

// Pack independent source files with their own destinations. Shared targets need global routing.
export function applicationGrid(
  types: Record<string, string>,
  lines: Link[],
): Layout | undefined {
  const sources = new Map<string, number[]>(),
    destinations = new Set<string>();
  for (const [id, t] of Object.entries(types)) {
    if (/^CI::Code::(Source|Config)$/.test(t)) sources.set(id, []);
    else if (/^CI::Endpoint::(HTTP|DB|SQL)$/.test(t)) destinations.add(id);
    else return;
  }
  if (sources.size < 7) return;
  for (const [i, { a, b }] of lines.entries()) {
    const group = sources.get(a);
    if (!group || !destinations.delete(b) || group.length >= 5) return;
    group.push(i);
  }
  if (destinations.size) return;
  const count = Math.max(
    2,
    Math.round(Math.sqrt((lines.length * 140 * 1.65) / 600)),
  );
  const heights = Array<number>(count).fill(25),
    pos: Layout["pos"] = {},
    paths: Layout["paths"] = [];
  for (const [id, edges] of sources) {
    if (!edges.length) return;
    const col = heights.indexOf(Math.min(...heights)),
      x = 25 + col * 600,
      y = heights[col],
      mid = (edges.length - 1) / 2;
    pos[id] = { x, y: y + mid * 112 };
    edges.forEach((index, j) => {
      const end = y + j * 112,
        start = pos[id].y + 43 + (j - mid) * 14,
        turn = x + 286 - Math.abs(j - mid) * 18;
      pos[lines[index].b] = { x: x + 366, y: end };
      paths[index] = [
        { x: x + 200, y: start },
        { x: turn, y: start },
        { x: turn, y: end + 43 },
        { x: x + 366, y: end + 43 },
      ];
    });
    heights[col] += 112 * edges.length + 28;
  }
  return {
    pos,
    frames: [],
    paths,
    w: count * 600 + 20,
    h: Math.max(...heights),
  };
}
