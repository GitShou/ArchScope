import type { ELK, ElkNode } from "elkjs/lib/elk-api";
import type { Graph, Link } from "./model";
import { icons } from "./icons";
import { applicationGrid, layered } from "./levels";
import {
  diagramColumns,
  networkGrid,
  improveRoutes,
  flowOrder,
} from "./flowLayout";
// esbuild keeps the module in the single offline bundle. Initialize it on first use.
let router: Promise<ELK> | undefined;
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

// System fonts vary by browser. Reserve a full em for Japanese characters
// and keep a width cap on labels near the edge of a card.
function glyph(s: string) {
  if (s.codePointAt(0)! > 127) return 1;
  if (/[MW@%#]/.test(s)) return 1;
  if (/[ .iIl|'-]/.test(s)) return 0.34;
  return /[A-Z]/.test(s) ? 0.74 : 0.61;
}
function ems(text: string) {
  return Array.from(text).reduce((sum, c) => sum + glyph(c), 0);
}
export function fitText(text: string, max: number, size: number) {
  return ems(text) * size > max * 0.9 ? max : undefined;
}
export function nameRows(name: string, physical = false): string[] {
  const width = physical ? 182 : 170;
  if (ems(name) * 15 <= width) return [name];
  const limit = width / (physical ? 12 : 14);
  const chars = Array.from(name);
  let best = Infinity,
    split = 0,
    left = 0;
  const total = ems(name);
  for (let i = 1; i < chars.length; i++) {
    left += glyph(chars[i - 1]);
    if (left > limit) break;
    const right = total - left;
    if (right > limit) continue;
    const boundary =
      /[ _./:-]/.test(chars[i - 1]) ||
      (/[a-z]/.test(chars[i - 1]) && /[A-Z]/.test(chars[i]));
    const cost = Math.abs(left - right) + (boundary ? 0 : 2);
    if (cost < best) {
      best = cost;
      split = i;
    }
  }
  if (split)
    return [chars.slice(0, split).join(""), chars.slice(split).join("")];
  // Preserve the identifying suffix even if a third line would be needed.
  let first = "",
    last = "";
  for (const c of chars) {
    if (ems(first + c) > limit) break;
    first += c;
  }
  const used = Array.from(first).length;
  for (let i = chars.length - 1; i >= used; i--) {
    if (ems("…" + chars[i] + last) > limit) break;
    last = chars[i] + last;
  }
  return [first, "…" + last];
}
export function NodeName({
  name,
  physical = false,
}: {
  name: string;
  physical?: boolean;
}) {
  const rows = nameRows(name, physical);
  const single = rows.length === 1;
  const x = physical ? 100 : 15;
  const y = physical ? (single ? 63 : 54) : single ? 66 : 55;
  const size = single ? 15 : physical ? 12 : 14;
  return (
    <text
      x={x}
      y={y}
      textAnchor={physical ? "middle" : "start"}
      fontWeight="600"
      fontSize={size}
      fill="#192c45"
    >
      {rows.map((row, i) => (
        <tspan
          key={i}
          x={x}
          y={y + i * (size + 2)}
          textLength={fitText(row, physical ? 182 : 170, size)}
          lengthAdjust="spacingAndGlyphs"
        >
          {row}
        </tspan>
      ))}
    </text>
  );
}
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
export function groups(
  g: Graph,
  placement?: Graph & { omitEmptyNetworks?: boolean },
) {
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
  if (placement && !placement.omitEmptyNetworks)
    for (const id of [...vpcs, ...subnets]) contents[id] ??= nodes[id];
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
      !(placement && (vpcs.includes(id) || subnets.includes(id))) &&
      n.stack_id &&
      g.cfn?.[n.stack_id.split("/")[0]] &&
      n.stack_id.includes("/")
    ) {
      // In the physical view one network can span multiple stacks. The full
      // configuration view instead groups settings by their owning stack.
      path.splice(placement ? path.length : 1, 0, [
        "Stack",
        n.stack_id.split("/").slice(1).join("/"),
        n.stack_id,
      ]);
    }
    paths[id] = path;
  }
  if (placement && !placement.omitEmptyNetworks) {
    // Only synthetic placeholders disappear when a component supplies the frame.
    for (const [id, path] of Object.entries(paths))
      for (const [, , key] of path) if (key && key !== id) occupied.add(key);
    for (const id of [...vpcs, ...subnets])
      if (occupied.has(id) && !Object.hasOwn(g.nodes, id)) delete paths[id];
  }
  return paths;
}

export async function planLayout(
  paths: Record<string, string[][]>,
  lines: Link[],
  columns: Record<string, number> | null,
  types: Record<string, string>,
  physical: boolean,
  mode: number,
): Promise<Layout> {
  const groups = Object.values(paths).flat();
  const scoped = groups.some(([kind]) =>
    ["VPC", "Stack", "Subnet", "Group", "AZ"].includes(kind),
  );
  const grid = applicationGrid(types, lines);
  if (grid) return grid;
  if (!groups.some(([kind]) => kind === "Group")) {
    const profile = columns
      ? { columns, titles: undefined }
      : !scoped
        ? diagramColumns(types, lines, mode)
        : undefined;
    const simple = profile && layered(profile.columns, lines, profile.titles);
    if (simple) return improveRoutes(simple, lines);
    const network = networkGrid(paths, types, lines, physical);
    if (network) return improveRoutes(network, lines);
  }
  const rank = flowOrder(types, lines);
  // A creation dependency can point back along a traffic path. Let ELK
  // place the traffic first and restore every original arrow afterwards.
  const active = new Set(
    lines
      .filter(
        (x) =>
          x.kind &&
          [
            "TRAFFIC",
            "EVENT",
            "TRIGGER",
            "PUBLISH",
            "DATA_ACCESS",
            "code",
          ].includes(x.kind) &&
          !x.inferred &&
          !x.conditional,
      )
      .map((x) => JSON.stringify([x.a, x.b])),
  );
  const routes = lines.map((line) =>
    line.kind === "DEPENDENCY" &&
    rank[line.a] > rank[line.b] &&
    active.has(JSON.stringify([line.b, line.a]))
      ? { ...line, a: line.b, b: line.a }
      : line,
  );
  const layout = await arrange(paths, routes, physical, types);
  for (let i = 0; i < routes.length; i++)
    if (routes[i] !== lines[i]) layout.paths[i]?.reverse();
  return improveRoutes(layout, lines);
}
export async function arrange(
  pathsById: Record<string, string[][]>,
  connections: Link[],
  physical = false,
  types?: Record<string, string>,
): Promise<Layout> {
  const root: ElkNode = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      ...(physical
        ? { "elk.layered.nodePlacement.bk.fixedAlignment": "BALANCED" }
        : {}),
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
  // A searched VPC or subnet is a real card inside its own frame. As in
  // networkGrid, only network placeholders absent from the view are empty.
  const isEmpty = (id: string) =>
    physical &&
    (types ? !Object.hasOwn(types, id) : pathsById[id]?.at(-1)?.[2] === id);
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
            "elk.layered.spacing.nodeNodeBetweenLayers": "132",
          },
        };
        parent.children!.push(group);
        meta.set(k, part);
      }
      parent = group;
    }
    const empty = isEmpty(id);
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
  const elk = await (router ??= import("elkjs/lib/elk.bundled.js").then(
    ({ default: Elk }) => new Elk(),
  ));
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
      } else if (!isEmpty(child.id)) pos[child.id] = p;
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
        const heading =
          physical && f.kind === "Account"
            ? "AWS Cloud"
            : f.kind === "Public" || f.kind === "Private"
              ? f.kind + " Subnet"
              : f.kind;
        const offset = icons[f.kind] ? 40 : 10;
        const max = f.w - offset - 10;
        const label =
          !f.label || ["AWS Account", "Region"].includes(f.label)
            ? ""
            : f.label;
        const chars = Array.from(label);
        const caption =
          heading +
          (label
            ? " · " +
              (chars.length > 24
                ? chars.slice(0, 13).join("") + "…" + chars.slice(-10).join("")
                : label)
            : "");
        const stroke: Record<string, string> = {
          Layer: "#177b78",
          Account: "#232f3e",
          Region: "#0878b7",
          VPC: "#24825b",
          Stack: "#786195",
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
                  ["AZ", "Region", "Subnets", "Stack"].includes(f.kind)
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
                y={f.y}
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
                x={f.x + offset}
                y={f.y + 22}
                fontSize="13"
                textLength={fitText(caption, max, 13)}
                lengthAdjust="spacingAndGlyphs"
                fontWeight="600"
                fill={stroke[f.kind] || "#43546a"}
              >
                {caption}
              </text>
            )}
          </g>
        );
      })}
    </>
  );
}
