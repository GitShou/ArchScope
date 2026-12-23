import ELK from "elkjs/lib/elk.bundled.js";
import type { ElkNode } from "elkjs/lib/elk-api";
import type { Graph, Link } from "./main";
import { icons } from "./icons";
const elk = new ELK();
type Pos = { x: number; y: number };
type Frame = Pos & {
  id: string;
  kind: string;
  label: string;
  w: number;
  h: number;
};
export type Layout = {
  w: number;
  h: number;
  pos: Record<string, Pos>;
  paths: Pos[][];
  frames: Frame[];
};
export function icon(type: string) {
  const [, service, resource] = type.split("::");
  if (service === "EC2" && resource !== "Instance")
    return icons[resource] || icons.Network;
  return (
    icons[service] ||
    icons[
      service === "Logs"
        ? "CloudWatch"
        : service === "ApiGatewayV2"
          ? "ApiGateway"
          : ""
    ]
  );
}
export function color(line: Link) {
  if (/SendMessage|SNS|SQS|PUBLISH/.test(line.label)) return "#bf5700";
  if (/EVENT|TRIGGER/.test(line.label)) return "#813bc1";
  if (/HTTP|TCP|UDP|TRAFFIC|TLS/.test(line.label)) return "#1268bd";
  if (line.src || /DATA|SQL/.test(line.label)) return "#008464";
  return "#697e96";
}
export function groups(g: Graph) {
  const nodes = g.nodes;
  const refs = Object.values(g.references || {}).filter(
    (r) =>
      r.status === "resolved" &&
      r.resolved_target_ids.length === 1 &&
      nodes[r.source_entity]?.state !== "false",
  );
  const lookup = (id: string, field: RegExp) =>
    refs
      .filter((r) => r.source_entity === id && field.test(r.path))
      .map((r) => r.resolved_target_ids[0])
      .filter((k) => nodes[k]);
  const byType = (kind: string) =>
    Object.keys(nodes).filter(
      (k) => nodes[k].type === "AWS::EC2::" + kind && nodes[k].state === "true",
    );
  const targets = (id: string, kind: string) =>
    lookup(id, /.*/).filter(
      (t) => nodes[t].type === "AWS::EC2::" + kind && nodes[t].state === "true",
    );
  const subnets = byType("Subnet");
  const vpcs = byType("VPC");
  const paths: Record<string, string[][]> = {};
  for (const [id, n] of Object.entries(nodes)) {
    if (n.type.startsWith("Summary::")) {
      paths[id] = [["Summary", "サービス別"]];
      continue;
    }
    if (/^CI::(Code|Endpoint|Kubernetes)::/.test(n.type)) {
      paths[id] = [["Application", n.type.split("::")[1]]];
      continue;
    }
    if (n.manualGroup) {
      paths[id] = [["Group", n.manualGroup]];
      continue;
    }
    if (n.type.startsWith("External::") || n.type.startsWith("Manual::")) {
      paths[id] = [];
      continue;
    }
    if (n.type.startsWith("CI::")) {
      paths[id] = [["Pipeline", "CI/CD"]];
      continue;
    }
    const path = [["Account", g.inventory?.account || "AWS Account"]];
    if (!/^AWS::(IAM|CloudFront|Route53)::/.test(n.type))
      path.push(["Region", g.inventory?.region || "Region"]);
    if (!/^AWS::(S3|DynamoDB|IAM|CloudFront|Route53)::/.test(n.type)) {
      const subs = subnets.includes(id)
        ? [id]
        : lookup(
            id,
            /\/(SubnetId|SubnetIds|Subnets|subnet_id|subnet_ids|subnets)(\/\d+)?$/,
          ).filter((k) => subnets.includes(k));
      const vs = new Set(
        [
          ...(vpcs.includes(id) ? [id] : lookup(id, /\/(VpcId|vpc_id)$/)),
          ...g.edges
            .filter(
              (e) =>
                e.kind === "CONTAINS" &&
                e.status === "confirmed" &&
                e.target_id === id,
            )
            .map((e) => e.source_id),
          ...targets(id, "RouteTable").flatMap((k) => targets(k, "VPC")),
          ...subs.flatMap((k) => lookup(k, /\/(VpcId|vpc_id)$/)),
        ].filter((k) => vpcs.includes(k)),
      );
      if (vs.size === 1) {
        const v = [...vs][0];
        path.push(["VPC", nodes[v].logical_id, v]);
        if (subs.length === 1) {
          const sub = subs[0],
            az = nodes[sub].expected?.AvailabilityZone;
          if (az) path.push(["AZ", String(az)]);
          const tables = byType("SubnetRouteTableAssociation")
            .filter((k) => lookup(k, /\/(SubnetId|subnet_id)$/).includes(sub))
            .flatMap((k) => targets(k, "RouteTable"));
          const routes = byType("Route").filter(
            (k) =>
              tables.length === 1 &&
              targets(k, "RouteTable").includes(tables[0]) &&
              nodes[k].expected?.DestinationCidrBlock === "0.0.0.0/0",
          );
          const gateways = routes.flatMap((k) => [
            ...targets(k, "InternetGateway"),
            ...targets(k, "NatGateway"),
          ]);
          const kind =
            gateways.length === 1 &&
            byType("InternetGateway").includes(gateways[0])
              ? "Public"
              : gateways.length === 1 &&
                  byType("NatGateway").includes(gateways[0])
                ? "Private"
                : "Subnet";
          path.push([kind, nodes[sub].logical_id, sub]);
        }
      }
    }
    if (
      g.stackGroups &&
      n.stack_id &&
      g.cfn?.[n.stack_id.split("/")[0]] &&
      n.stack_id.includes("/")
    ) {
      path.splice(1, 0, [
        "Stack",
        n.stack_id.split("/").slice(1).join("/"),
        n.stack_id,
      ]);
    }
    paths[id] = path;
  }
  return paths;
}
export async function arrange(
  pathsById: Record<string, string[][]>,
  connections: Link[],
): Promise<Layout> {
  const root: ElkNode = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.hierarchyHandling": "INCLUDE_CHILDREN",
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.spacing.nodeNode": "52",
      "elk.layered.spacing.nodeNodeBetweenLayers": "140",
      "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
    },
    children: [],
    edges: connections.map((e, i) => ({
      id: "edge" + i,
      sources: [e.a],
      targets: [e.b],
    })),
  };
  const meta = new Map<string, string[]>();
  for (const [id, path] of Object.entries(pathsById)) {
    let parent = root;
    for (const part of path) {
      const k = parent.id + "/" + JSON.stringify(part);
      let group: ElkNode | undefined = parent.children!.find((n) => n.id === k);
      if (!group) {
        group = {
          id: k,
          children: [],
          layoutOptions: {
            "elk.padding": "[top=52,left=26,bottom=26,right=26]",
            "elk.spacing.nodeNode": "44",
            "elk.layered.spacing.nodeNodeBetweenLayers": "132",
          },
        };
        parent.children!.push(group);
        meta.set(k, part);
      }
      parent = group;
    }
    parent.children!.push({ id, width: 200, height: 86 });
  }
  const endpoints = new Set(connections.flatMap((e) => [e.a, e.b]));
  const tiled = new Map<string, ElkNode[]>();
  function pack(parent: ElkNode) {
    const free = (parent.children || []).filter(
      (n) => !n.children && !endpoints.has(n.id),
    );
    for (const child of parent.children || []) if (child.children) pack(child);
    if (free.length < 4) return;
    const id = "grid:" + parent.id;
    tiled.set(id, free);
    parent.children = parent.children!.filter((n) => !free.includes(n));
    parent.children.push({
      id,
      width: 3 * 224 - 24,
      height: Math.ceil(free.length / 3) * 110 - 24,
    });
  }
  pack(root);
  const g = await elk.layout(root);
  const pos: Record<string, Pos> = {},
    paths: Pos[][] = [],
    frames: Frame[] = [];
  const origins = new Map<string, Pos>();
  function visit(n: ElkNode, x: number, y: number) {
    origins.set(n.id, { x, y });
    for (const child of n.children || []) {
      const p = { x: x + child.x!, y: y + child.y! },
        tag = meta.get(child.id);
      if (tag) {
        frames.push({
          ...p,
          id: child.id,
          kind: tag[0],
          label: tag[1],
          w: child.width!,
          h: child.height!,
        });
        visit(child, p.x, p.y);
      } else if (tiled.has(child.id)) {
        tiled.get(child.id)!.forEach((n, i) => {
          pos[n.id] = {
            x: p.x + (i % 3) * 224,
            y: p.y + Math.floor(i / 3) * 110,
          };
        });
      } else pos[child.id] = p;
    }
  }
  visit(g, 0, 0);
  function route(n: ElkNode) {
    for (const e of n.edges || []) {
      const s = e.sections?.[0],
        base = origins.get((e as { container?: string }).container || n.id)!;
      if (s)
        paths[Number(e.id.slice(4))] = [
          s.startPoint,
          ...(s.bendPoints || []),
          s.endPoint,
        ].map((p) => ({ x: base.x + p.x, y: base.y + p.y }));
    }
    n.children?.forEach(route);
  }
  route(g);
  return { pos, paths, frames, w: g.width! + 40, h: g.height! + 40 };
}
export function Frames({ frames }: { frames: Frame[] }) {
  return (
    <>
      {frames.map((f) => {
        const stroke: Record<string, string> = {
          Layer: "#177b78",
          Account: "#232f3e",
          Region: "#0878b7",
          VPC: "#24825b",
          AZ: "#3185ab",
          Private: "#2582ac",
          Public: "#598b16",
        };
        return (
          <g key={f.id} data-boundary={f.kind}>
            <rect
              x={f.x}
              y={f.y}
              width={f.w}
              height={f.h}
              stroke={stroke[f.kind] || "#8394a6"}
              strokeDasharray={
                ["AZ", "Region"].includes(f.kind) ? "6 5" : undefined
              }
              fill={
                f.kind === "Public"
                  ? "#eff8e8"
                  : f.kind === "Private"
                    ? "#eaf5fd"
                    : "#fff"
              }
            />
            {icons[f.kind] && (
              <image
                x={f.x}
                y={f.y}
                width="32"
                height="32"
                href={icons[f.kind]}
              />
            )}
            <text
              x={f.x + 40}
              y={f.y + 22}
              fontSize="13"
              fontWeight="600"
              fill={stroke[f.kind] || "#43546a"}
            >
              {f.kind === "Public" || f.kind === "Private"
                ? f.kind + " Subnet"
                : f.kind}
              {["AWS Account", "Region"].includes(f.label)
                ? ""
                : " · " + f.label.slice(0, 24)}
            </text>
          </g>
        );
      })}
    </>
  );
}
