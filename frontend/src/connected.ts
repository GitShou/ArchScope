import { applyEdits, clear, linkKey, type Edit } from "./editModel";
import type { Graph, Link } from "./model";
import { links } from "./relations";

// A shared snapshot is a closed graph, even when it contains no connections.
export function connectedView(
  g: Graph,
  root: string,
  edit: Edit,
  sharedLinks?: Link[],
): { nodes: Graph["nodes"]; lines: Link[]; distance: Map<string, number> } {
  const source =
    sharedLinks !== undefined
      ? { nodes: g.nodes, lines: sharedLinks }
      : applyEdits(g, links(g, true), {
          ...clear,
          external: edit.external,
          added: edit.added,
        });
  const distance = new Map<string, number>();
  if (!Object.hasOwn(source.nodes, root))
    return { nodes: {}, lines: [], distance };

  // An inactive root can still be inspected, but must not bridge other nodes.
  const neighbors = new Map<string, string[]>();
  for (const [id, node] of Object.entries(source.nodes)) {
    if (
      node.state !== "false" &&
      node.state !== "inactive" &&
      node.tf_instances?.length !== 0
    )
      neighbors.set(id, []);
  }
  const unique = new Map<string, Link>();
  for (const line of source.lines) {
    const a = neighbors.get(line.a);
    const b = neighbors.get(line.b);
    if (!a || !b || line.a === line.b) continue;
    const key = linkKey(line);
    if (unique.has(key)) continue;
    unique.set(key, line);
    a.push(line.b);
    b.push(line.a);
  }

  const queue = [root];
  distance.set(root, 0);
  for (let i = 0; i < queue.length; i++) {
    const id = queue[i];
    const hops = distance.get(id)! + 1;
    for (const next of neighbors.get(id) ?? []) {
      if (distance.has(next)) continue;
      distance.set(next, hops);
      queue.push(next);
    }
  }

  // Keep every relation in the component, not just the traversal tree.
  return {
    nodes: Object.fromEntries(queue.map((id) => [id, source.nodes[id]])),
    lines: [...unique.values()].filter((line) => distance.has(line.a)),
    distance,
  };
}

// Distances are shortest paths in the unmasked component. Retain every
// connection within the requested range, including links across branches.
export function withinHops(
  component: ReturnType<typeof connectedView>,
  limit: number | "all",
) {
  if (limit === "all") return component;
  const distance = new Map<string, number>();
  for (const [id, hops] of component.distance) {
    if (hops <= limit) distance.set(id, hops);
  }
  if (distance.size === component.distance.size) return component;
  return {
    nodes: Object.fromEntries(
      Array.from(distance.keys(), (id) => [id, component.nodes[id]]),
    ),
    lines: component.lines.filter(
      (line) => distance.has(line.a) && distance.has(line.b),
    ),
    distance,
  };
}
