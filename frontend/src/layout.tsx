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
  captionBelow?: boolean;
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
export function groups(g: Graph, placement?: Graph) {
  // Layout sees only the displayed nodes, but classification still needs route
  // tables, gateway attachments, subnets and confirmed membership evidence.
  const nodes = placement?.nodes ?? g.nodes;
  const refs = Object.values(g.references || {}).filter(
    (r) =>
      r.status === "resolved" &&
      r.resolved_target_ids.length === 1 &&
      nodes[r.source_entity]?.state !== "false",
  );
  const bySource = new Map<string, typeof refs>();
  for (const r of refs) {
    if (!bySource.has(r.source_entity)) bySource.set(r.source_entity, []);
    bySource.get(r.source_entity)!.push(r);
  }
  const lookup = (id: string, field: RegExp) =>
    (bySource.get(id) || [])
      .filter((r) => field.test(r.path))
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
  const occupied = new Set<string>();
  const contents = { ...g.nodes };
  if (placement)
    for (const id of [...vpcs, ...subnets]) contents[id] = nodes[id];
  for (const [id, n] of Object.entries(contents)) {
    if (n.type.startsWith("Summary::")) {
      paths[id] = [["Summary", "サービス別"]];
      continue;
    }
    if (placement && !n.type.startsWith("AWS::")) {
      // A connection endpoint alone gives no evidence of deployment inside AWS.
      paths[id] = n.manualGroup
        ? [["Group", n.manualGroup]]
        : n.type.startsWith("CI::Kubernetes::")
          ? [["Kubernetes", ""]]
          : [];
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
    if (
      (!placement || g.inventory?.region) &&
      !/^AWS::(IAM|CloudFront|Route53)::/.test(n.type)
    )
      path.push(["Region", g.inventory?.region || "Region"]);
    if (!/^AWS::(S3|DynamoDB|IAM|CloudFront|Route53)::/.test(n.type)) {
      const subs = subnets.includes(id)
        ? [id]
        : lookup(
            id,
            /\/(SubnetId|SubnetIds|Subnets|subnet_id|subnet_ids|subnets)(\/\d+)?$/,
          ).filter((k) => subnets.includes(k));
      if (placement) {
        for (const e of placement.edges) {
          if (
            e.status === "confirmed" &&
            e.kind === "ASSOCIATION" &&
            e.source_id === id &&
            subnets.includes(e.target_id)
          )
            subs.push(e.target_id);
        }
        for (const k of lookup(
          id,
          /\/(VPCZoneIdentifier|vpc_zone_identifier)(\/\d+)?$/,
        ))
          if (subnets.includes(k)) subs.push(k);
        for (const group of lookup(
          id,
          /\/(DBSubnetGroupName|db_subnet_group_name|CacheSubnetGroupName|subnet_group_name)$/,
        ))
          for (const k of targets(group, "Subnet")) subs.push(k);
        subs.splice(0, subs.length, ...new Set(subs));
      }
      const vs = new Set(
        [
          ...(vpcs.includes(id) ? [id] : lookup(id, /\/(VpcId|vpc_id)$/)),
          ...(placement && n.type === "AWS::EC2::InternetGateway"
            ? byType("VPCGatewayAttachment")
                .filter((k) => targets(k, "InternetGateway").includes(id))
                .flatMap((k) => targets(k, "VPC"))
            : []),
          ...(placement ?? g).edges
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
      }
      if (
        subs.length === 1 &&
        (vs.size === 1 || (placement && vs.size === 0))
      ) {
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
      } else if (placement && subs.length > 1 && vs.size === 1) {
        const ids = subs.sort();
        const names = ids.map((k) => nodes[k].logical_id).join(" / ");
        path.push([
          "Subnets",
          names.length <= 22 ? names : ids.length + " サブネット",
          JSON.stringify(ids),
        ]);
        for (const k of ids) occupied.add(k);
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
  if (placement) {
    // Empty networks keep a labelled frame without another VPC/subnet card.
    for (const [id, path] of Object.entries(paths))
      for (const [, , key] of path) if (key && key !== id) occupied.add(key);
    for (const id of [...vpcs, ...subnets])
      if (occupied.has(id)) delete paths[id];
  }
  return paths;
}
export async function arrange(
  pathsById: Record<string, string[][]>,
  connections: Link[],
  physical = false,
): Promise<Layout> {
  const root: ElkNode = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": physical ? "DOWN" : "RIGHT",
      ...(physical
        ? { "elk.layered.nodePlacement.bk.fixedAlignment": "BALANCED" }
        : {}),
      "elk.hierarchyHandling": "INCLUDE_CHILDREN",
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.spacing.nodeNode": "52",
      "elk.layered.spacing.nodeNodeBetweenLayers": physical ? "60" : "140",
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
            "elk.padding": physical
              ? "[top=40,left=18,bottom=16,right=18]"
              : "[top=52,left=26,bottom=26,right=26]",
            "elk.spacing.nodeNode": "44",
            "elk.layered.spacing.nodeNodeBetweenLayers": physical
              ? "60"
              : "132",
          },
        };
        parent.children!.push(group);
        meta.set(k, part);
      }
      parent = group;
    }
    const empty = physical && path.at(-1)?.[2] === id;
    parent.children!.push({
      id,
      width: 200,
      height: empty ? 12 : 86,
      ...(physical
        ? {
            layoutOptions: {
              "elk.portAlignment.default": "CENTER",
              "elk.spacing.portPort": "12",
            },
          }
        : {}),
    });
  }
  const endpoints = new Set(connections.flatMap((e) => [e.a, e.b]));
  const tiled = new Map<string, ElkNode[]>();
  const incoming = new Set(connections.map((e) => e.b));
  const outgoing = new Set(connections.map((e) => e.a));
  const captionBelow = new Set<string>();
  function pack(parent: ElkNode) {
    const free = (parent.children || []).filter(
      (n) => !n.children && !endpoints.has(n.id),
    );
    for (const child of parent.children || []) if (child.children) pack(child);
    // Keep incoming arrows clear of the label on a destination subnet.
    if (
      physical &&
      ["Subnet", "Subnets", "Public", "Private"].includes(
        meta.get(parent.id)?.[0] || "",
      ) &&
      parent.children?.some((n) => incoming.has(n.id)) &&
      !parent.children.some((n) => outgoing.has(n.id))
    ) {
      captionBelow.add(parent.id);
      parent.layoutOptions!["elk.padding"] =
        "[top=16,left=18,bottom=40,right=18]";
    }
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
          captionBelow: captionBelow.has(child.id),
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
      } else if (!physical || pathsById[child.id]?.at(-1)?.[2] !== child.id)
        pos[child.id] = p;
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
export function Frames({
  frames,
  physical,
  captions = false,
}: {
  frames: Frame[];
  physical?: boolean;
  captions?: boolean;
}) {
  return (
    <>
      {frames.map((f) => {
        const stroke: Record<string, string> = {
          Layer: "#177b78",
          Account: "#232f3e",
          Region: "#0878b7",
          VPC: "#24825b",
          AZ: "#3185ab",
          ...(physical ? { Subnet: "#48779c", Subnets: "#48779c" } : {}),
          Private: "#2582ac",
          Public: "#598b16",
        };
        return (
          <g
            key={f.id}
            data-boundary={!physical || captions ? f.kind : undefined}
          >
            {!captions && (
              <rect
                x={f.x}
                y={f.y}
                width={f.w}
                height={f.h}
                stroke={stroke[f.kind] || "#8394a6"}
                strokeDasharray={
                  ["AZ", "Region", "Subnets"].includes(f.kind)
                    ? "6 5"
                    : undefined
                }
                fill={
                  f.kind === "Public"
                    ? "#eff8e8"
                    : f.kind === "Private"
                      ? "#eaf5fd"
                      : physical && ["Subnet", "Subnets"].includes(f.kind)
                        ? "#f0f6fb"
                        : "#fff"
                }
              />
            )}
            {!captions && icons[f.kind] && (
              <image
                x={f.x}
                y={f.captionBelow ? f.y + f.h - 32 : f.y}
                width="32"
                height="32"
                href={icons[f.kind]}
              />
            )}
            {(!physical || captions) && (
              <text
                stroke={physical ? "white" : undefined}
                strokeWidth={physical ? 4 : undefined}
                paintOrder="stroke"
                x={f.x + (physical && !icons[f.kind] ? 10 : 40)}
                y={f.y + (f.captionBelow ? f.h - 10 : 22)}
                fontSize="13"
                fontWeight="600"
                fill={stroke[f.kind] || "#43546a"}
              >
                {physical && f.kind === "Account"
                  ? "AWS Cloud"
                  : f.kind === "Public" || f.kind === "Private"
                    ? f.kind + " Subnet"
                    : f.kind}
                {!f.label || ["AWS Account", "Region"].includes(f.label)
                  ? ""
                  : " · " + f.label.slice(0, 24)}
              </text>
            )}
          </g>
        );
      })}
    </>
  );
}
