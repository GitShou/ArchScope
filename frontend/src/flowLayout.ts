import type { Layout } from "./layout";
import type { Link } from "./model";
import { resourceTier } from "./levels";

type Point = Layout["pos"][string];
type Box = Point & { w: number; h: number };
type Frame = Layout["frames"][number];
type Groups = Record<string, string[][]>;
type Types = Record<string, string>;

function operational(line: Link) {
  return (
    !line.inferred &&
    /^(TRAFFIC|TRIGGER|DATA_ACCESS|EVENT|PUBLISH|DNS|HTTP|DB|SQL|TCP|UDP|TLS|code|SERVICE_DNS)$/.test(
      line.kind ?? line.label,
    )
  );
}

// Only confirmed flow evidence influences the ranking. These ranks guide
// layout, never the direction or existence of a rendered relationship.
export function flowOrder(types: Types, lines: Link[], dependencies = false) {
  const ids = Object.keys(types).sort();
  const ranks: Record<string, number> = {};
  const incoming = new Map<string, number>(ids.map((id) => [id, 0]));
  const outgoing = new Map<string, string[]>();
  for (const line of lines) {
    if (!dependencies && (!operational(line) || line.conditional)) continue;
    if (!incoming.has(line.a) || !incoming.has(line.b)) continue;
    incoming.set(line.b, incoming.get(line.b)! + 1);
    if (!outgoing.has(line.a)) outgoing.set(line.a, []);
    outgoing.get(line.a)!.push(line.b);
  }
  for (const id of ids) {
    const type = types[id];
    const base = resourceTier(type);
    ranks[id] = dependencies
      ? 0
      : /::(InternetGateway|ClientVpnEndpoint|VPNGateway)$/.test(type)
        ? 0
        : /^AWS::(Scheduler|Events)::/.test(type)
          ? 2
          : base === 0 && incoming.get(id)
            ? 5
            : base === 7
              ? 3
              : base;
  }
  const ready = ids.filter((id) => !incoming.get(id));
  for (const id of ready) {
    for (const next of outgoing.get(id) ?? []) {
      // A cycle retains the normal service order instead of repeatedly
      // advancing its members through non-existent columns.
      incoming.set(next, incoming.get(next)! - 1);
      if (!incoming.get(next)) ready.push(next);
      ranks[next] = Math.max(ranks[next], ranks[id] + 1);
    }
  }
  return ranks;
}

const profiles: Record<number, { titles: string[]; rules: RegExp[] }> = {
  2: {
    titles: ["外部・入口", "ルーティング", "サブネット", "接続先", "制御"],
    rules: [
      /InternetGateway|CloudFront|Route53|VPNGateway/,
      /RouteTable|::Route$|NatGateway|TransitGateway|::VPC$/,
      /Subnet/,
      /Instance|LoadBalancer|Endpoint|NetworkInterface/,
    ],
  },
  3: {
    titles: [
      "入口",
      "アプリケーション",
      "メッセージ",
      "データ・接続先",
      "設定",
    ],
    rules: [
      /ApiGateway|LoadBalancer|CloudFront/,
      /::(Code|ECS|EKS|Lambda|Serverless|Kubernetes|StepFunctions|AppRunner|Batch|ElasticBeanstalk)::|::Instance$/,
      /SQS|SNS|Events/,
      /Endpoint|DynamoDB|RDS|S3|Cache/,
    ],
  },
  5: {
    titles: ["外部", "境界", "内部"],
    rules: [
      /^(External|OnPrem|CI::Endpoint)::|InternetGateway/,
      /Route53|CloudFront|ApiGateway|GlobalAccelerator|VPN|Peering|DirectConnect/,
    ],
  },
  6: {
    titles: ["利用元", "ユーザー・ロール", "ポリシー", "参照先"],
    rules: [
      /Lambda|Instance|ECS|CodeBuild|StepFunctions/,
      /::(Role|User|Group|PermissionSet)$/,
      /Policy|IAM|SSO/,
    ],
  },
  7: {
    titles: ["監視対象", "ログ・メトリクス", "アラーム", "通知先"],
    rules: [
      /^(?!.*(?:CloudWatch|Logs|XRay|Synthetics|Grafana|Prometheus|SNS|SQS))/,
      /Logs|XRay|Synthetics|Grafana|Prometheus|Dashboard/,
      /CloudWatch/,
    ],
  },
  8: {
    titles: ["ソース", "ビルド", "成果物", "デプロイ"],
    rules: [
      /Source|CodeCommit|Pipeline|Workflow/,
      /Build|Job|Command|Docker/,
      /ECR|Artifact|S3/,
    ],
  },
  9: {
    titles: ["入口・通信", "処理", "データ", "関連設定"],
    rules: [
      /ApiGateway|CloudFront|Route53|LoadBalancer|Gateway/,
      /Lambda|Instance|ECS|EKS|StepFunctions/,
      /RDS|S3|DynamoDB|Cache|OpenSearch/,
    ],
  },
};

export function diagramColumns(types: Types, lines: Link[], mode: number) {
  if (mode === 4 || mode === 10) {
    const columns = flowOrder(
      types,
      mode === 4
        ? lines.filter((line) => !line.conditional && operational(line))
        : lines,
      true,
    );
    const max = Math.max(...Object.values(columns));
    if (max < 1 || max > 10) return;
    return {
      columns,
      titles: Array.from({ length: max + 1 }, (_, i) =>
        mode === 4
          ? i === 0
            ? "送信元"
            : i === max
              ? "送信先"
              : "処理 " + i
          : i === 0
            ? "依存元"
            : "依存先 " + i,
      ),
    };
  }
  const profile = profiles[mode];
  if (!profile) return;
  const columns: Record<string, number> = {};
  for (const [id, type] of Object.entries(types)) {
    const rank = profile.rules.findIndex((rule) => rule.test(type));
    columns[id] = rank < 0 ? profile.rules.length : rank;
  }
  return { columns, titles: profile.titles };
}

type Lane = {
  id: string;
  tag?: string[];
  children: Map<string, Lane>;
  card?: string;
  left: number;
  right: number;
  top: number;
  height: number;
};

// Place equivalent AZs in parallel rows. A multi-subnet component remains
// a sibling of the AZs. Never duplicate a node to make the shape symmetric.
export function networkGrid(
  paths: Groups,
  types: Types,
  links: Link[],
  physical: boolean,
): Layout | undefined {
  const ids = Object.keys(paths).sort();
  if (
    ids.length > 96 ||
    links.length > 128 ||
    new Set(
      ids.flatMap((id) =>
        paths[id].filter((part) => part[0] === "AZ").map((part) => part[1]),
      ),
    ).size < 2
  )
    return;
  const ranks = flowOrder(types, links);
  const keys = [...new Set(Object.values(ranks))].sort((a, b) => a - b);
  if (keys.length > 12) return;
  const lane = (id: string, tag?: string[]): Lane => ({
    id,
    tag,
    children: new Map(),
    left: Infinity,
    right: -Infinity,
    top: 0,
    height: 0,
  });
  const root = lane("network");
  let depth = 0;
  for (const id of ids) {
    let parent = root;
    const path = paths[id];
    depth = Math.max(depth, path.length);
    for (const tag of path) {
      const key = JSON.stringify(tag);
      if (!parent.children.has(key))
        parent.children.set(key, lane(parent.id + "/" + key, tag));
      parent = parent.children.get(key)!;
    }
    const empty = physical && !Object.hasOwn(types, id);
    const item = lane(id);
    item.left = item.right = Math.max(0, keys.indexOf(ranks[id]));
    item.height = empty ? 10 : 86;
    if (!empty) item.card = id;
    parent.children.set("card:" + id, item);
  }
  function pack(box: Lane) {
    if (!box.children.size) return;
    const children = [...box.children.values()];
    children.forEach(pack);
    const zones = children.filter((item) => item.tag?.[0] === "AZ");
    if (zones.length > 1) {
      const left = Math.min(...zones.map((item) => item.left));
      const right = Math.max(...zones.map((item) => item.right));
      const height = Math.max(...zones.map((item) => item.height));
      for (const item of zones) Object.assign(item, { left, right, height });
    }
    const levels: number[] = [];
    children.sort(
      (a, b) => a.left - b.left || b.right - a.right || (a.id < b.id ? -1 : 1),
    );
    for (const item of children) {
      box.left = Math.min(box.left, item.left);
      box.right = Math.max(box.right, item.right);
      item.top = box === root ? 0 : 44;
      for (let col = item.left; col <= item.right; col++)
        item.top = Math.max(item.top, levels[col] ?? 0);
      for (let col = item.left; col <= item.right; col++)
        levels[col] = item.top + item.height + 40;
      box.height = Math.max(box.height, item.top + item.height + 18);
    }
  }
  pack(root);
  const step = 344 + depth * 36,
    origin = 48 + depth * 18;
  const pos: Layout["pos"] = {},
    frames: Frame[] = [];
  function draw(box: Lane, top: number, level: number) {
    const margin = (depth - level + 1) * 18;
    const x = origin + box.left * step;
    const y = top + box.top;
    if (box.card) pos[box.card] = { x, y };
    if (box.tag)
      frames.push({
        id: box.id,
        kind: box.tag[0],
        label: box.tag[1],
        x: x - margin,
        y,
        w: (box.right - box.left) * step + 200 + 2 * margin,
        h: box.height,
      });
    for (const child of box.children.values()) draw(child, y, level + 1);
  }
  draw(root, 20, 0);
  return {
    pos,
    frames,
    w: origin + root.right * step + 200 + depth * 18 + 68,
    h: root.height + 88,
    paths: [],
  };
}

function edges(path: Point[]) {
  return path
    .slice(1)
    .map((p, i) => ({
      x: Math.min(p.x, path[i].x),
      y: Math.min(p.y, path[i].y),
      w: Math.abs(p.x - path[i].x),
      h: Math.abs(p.y - path[i].y),
    }))
    .filter((a) => a.w || a.h);
}
function cuts(a: Box, b: Box) {
  return (
    a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y
  );
}

// Compare straight and orthogonal alternatives against existing paths. Keep
// the original routing whenever no safe improvement exists.
export function improveRoutes(layout: Layout, lines: Link[]): Layout {
  if (!lines.length || lines.length > 500) return layout;
  const cards = Object.values(layout.pos).map((p) => ({ ...p, w: 200, h: 86 }));
  const headers = layout.frames.map((f) => ({ ...f, h: 32 }));
  const paths = lines.map((_, i) => layout.paths[i] ?? []);
  const all = paths.map(edges);
  const score = (parts: Box[], index: number) => {
    let cost = 0;
    for (const part of parts) {
      if (cards.some((card) => cuts(part, card))) return Infinity;
      cost += part.w + part.h + 8;
      if (headers.some((h) => cuts(part, h))) cost += 2000;
      for (let j = 0; j < all.length; j++) {
        if (j === index) continue;
        for (const other of all[j]) {
          if (cuts(part, other)) cost += 1e7;
          else if (
            (part.h === 0 &&
              other.h === 0 &&
              part.y === other.y &&
              part.x < other.x + other.w &&
              part.x + part.w > other.x) ||
            (part.w === 0 &&
              other.w === 0 &&
              part.x === other.x &&
              part.y < other.y + other.h &&
              part.y + part.h > other.y)
          )
            cost += 160;
        }
      }
    }
    return cost;
  };
  for (const [i, line] of lines.entries()) {
    const a = layout.pos[line.a],
      b = layout.pos[line.b];
    if (!a || !b) continue;
    const direction = b.x >= a.x ? 1 : -1;
    const start = { x: a.x + (direction > 0 ? 200 : 0), y: a.y + 43 };
    const end = {
      x: b.x + (direction > 0 && a.x !== b.x ? 0 : 200),
      y: b.y + 43,
    };
    let best = paths[i].length ? score(all[i], i) : Infinity;
    function consider(path: Point[]) {
      const parts = edges(path);
      const cost = score(parts, i);
      if (cost >= best) return;
      best = cost;
      paths[i] = path;
      all[i] = parts;
    }
    if (a.x === b.x || Math.abs(b.x - a.x) > 240) {
      const bend = start.x + direction * (24 + (i % 5) * 7);
      for (const x of [
        bend,
        ...(a.x === b.x ? [] : [(start.x + end.x) / 2, end.x - direction * 30]),
      ]) {
        if (x < 4 || x > layout.w - 24) continue;
        consider([start, { x, y: start.y }, { x, y: end.y }, end]);
      }
      if (!paths[i].length || (best >= 1e7 && lines.length <= 96)) {
        const other = a.x === b.x ? bend : end.x - direction * 26;
        for (const y of [
          a.y - 22,
          b.y - 22,
          a.y + 108,
          b.y + 108,
          layout.h - 32,
        ]) {
          if (y < 4 || y > layout.h - 24) continue;
          consider([
            start,
            { x: bend, y: start.y },
            { x: bend, y },
            { x: other, y },
            { x: other, y: end.y },
            end,
          ]);
        }
      }
    }
  }
  return { ...layout, paths };
}
