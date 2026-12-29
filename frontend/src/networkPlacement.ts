import type { Graph } from "./model";

type Index = Map<string, string[]>;

function append(index: Index, id: string, values: string[]) {
  const list = index.get(id);
  if (list) {
    for (const value of values) list.push(value);
  } else {
    index.set(id, [...values]);
  }
}

function referenceIndex(g: Graph, nodes: Graph["nodes"]) {
  const active = new Map<string, Set<string>>();
  for (const [id, node] of Object.entries(nodes)) {
    if (node.state !== "true" || !node.type?.startsWith("AWS::EC2::")) continue;
    if (!active.has(node.type)) active.set(node.type, new Set());
    active.get(node.type)!.add(id);
  }
  const byType = (kind: string) =>
    active.get("AWS::EC2::" + kind) ?? new Set<string>();
  const refs = new Map<string, { path: string; id: string }[]>();
  for (const ref of Object.values(g.references ?? {})) {
    const { source_entity: source, resolved_target_ids: ids } = ref;
    if (
      ref.status !== "resolved" ||
      ids.length !== 1 ||
      nodes[source]?.state === "false" ||
      !nodes[ids[0]]
    )
      continue;
    if (!refs.has(source)) refs.set(source, []);
    refs.get(source)!.push({ path: ref.path, id: ids[0] });
  }
  const lookup = (id: string, field: RegExp) =>
    (refs.get(id) ?? []).filter((r) => field.test(r.path)).map((r) => r.id);
  const targets = (id: string, kind: string) => {
    const members = active.get("AWS::EC2::" + kind);
    if (!members) return [];
    return (refs.get(id) ?? [])
      .filter((r) => members.has(r.id))
      .map((r) => r.id);
  };

  return { byType, lookup, targets };
}

// Two associations to the same table still count as ambiguous, while
// repeated matches within a single source count only once.
function classifySubnets(
  nodes: Graph["nodes"],
  { byType, lookup, targets }: ReturnType<typeof referenceIndex>,
) {
  const tables: Index = new Map();
  for (const id of byType("SubnetRouteTableAssociation")) {
    const destinations = targets(id, "RouteTable");
    for (const sub of new Set(lookup(id, /\/(SubnetId|subnet_id)$/)))
      append(tables, sub, destinations);
  }

  const gateways: Index = new Map();
  for (const id of byType("Route")) {
    if (nodes[id].expected?.DestinationCidrBlock !== "0.0.0.0/0") continue;
    const hops = [
      ...targets(id, "InternetGateway"),
      ...targets(id, "NatGateway"),
    ];
    for (const table of new Set(targets(id, "RouteTable")))
      append(gateways, table, hops);
  }
  function subnetKind(sub: string) {
    const routes = tables.get(sub);
    const hops = routes?.length === 1 ? gateways.get(routes[0]) : undefined;
    if (hops?.length !== 1) return "Subnet";
    return nodes[hops[0]].type === "AWS::EC2::InternetGateway"
      ? "Public"
      : "Private";
  }

  return subnetKind;
}

// The placement graph includes settings hidden from the displayed cards.
// Each confirmed relationship enters the index in its lookup direction.
export function networkPlacement(g: Graph, placement?: Graph) {
  const { nodes, edges } = placement ?? g;
  const refs = referenceIndex(g, nodes);
  const { byType, targets } = refs;
  const subnets = byType("Subnet");
  const vpcs = byType("VPC");
  const associations: Index = new Map();
  const containers: Index = new Map();
  for (const edge of edges) {
    if (edge.status !== "confirmed") continue;
    if (edge.kind === "CONTAINS" && vpcs.has(edge.source_id))
      append(containers, edge.target_id, [edge.source_id]);
    if (placement && edge.kind === "ASSOCIATION" && subnets.has(edge.target_id))
      append(associations, edge.source_id, [edge.target_id]);
  }

  const attached: Index = new Map();
  if (placement) {
    for (const id of byType("VPCGatewayAttachment")) {
      const owners = targets(id, "VPC");
      for (const gateway of new Set(targets(id, "InternetGateway")))
        append(attached, gateway, owners);
    }
  }

  return {
    nodes,
    subnets,
    vpcs,
    lookup: refs.lookup,
    targets,
    associations,
    containers,
    attached,
    subnetKind: classifySubnets(nodes, refs),
  };
}
