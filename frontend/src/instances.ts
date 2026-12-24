import type { Graph } from "./model";

// Keep block IDs stable for AWS mappings, annotations and history. Only the
// diagram materializes anonymous per-instance IDs selected by the analyzer.
export function instanceGraph(graph: Graph): Graph {
  const nodes: Graph["nodes"] = {};
  const groups = new Map<string, Set<string>>();
  for (const node of Object.values(graph.nodes)) {
    if (!node.tf_instances) {
      nodes[node.id] = node;
      continue;
    }
    const members = new Set<string>();
    groups.set(node.id, members);
    for (const { id, index } of node.tf_instances) {
      members.add(id);
      const suffix = " [" + index + "]";
      nodes[id] = {
        ...node,
        id,
        instance_count: undefined,
        annotation: node.annotation?.label
          ? { label: node.annotation.label + suffix, note: "" }
          : undefined,
        tf_instances: undefined,
        tf_block: node.id,
        logical_id: node.logical_id + suffix,
      };
    }
  }
  const edges: Graph["edges"] = [];
  const pairs = new Map<
    string,
    NonNullable<Graph["edges"][number]["tf_pairs"]>
  >();
  const key = (a: string, b: string) => JSON.stringify([a, b]);
  for (const edge of graph.edges) {
    if (edge.tf_pairs)
      pairs.set(key(edge.source_id, edge.target_id), edge.tf_pairs);
  }
  let missing = 0;
  for (const edge of graph.edges) {
    const { source_id: a, target_id: b } = edge;
    const publish = (source_id: string, target_id: string) => {
      const evidence_sites = edge.evidence_sites?.map((site) => {
        const via = groups.get(site.node);
        const node =
          site.node === a
            ? source_id
            : site.node === b
              ? target_id
              : via?.size === 1
                ? [...via][0]
                : site.node;
        return { ...site, node };
      });
      edges.push({
        ...edge,
        source_id,
        target_id,
        ...(evidence_sites && { evidence_sites }),
      });
    };
    if (!groups.has(a) && !groups.has(b)) {
      publish(a, b);
      continue;
    }
    const from = groups.get(a) ?? new Set([a]);
    const to = groups.get(b) ?? new Set([b]);
    if (!from.size || !to.size) continue;
    const known = edge.tf_pairs ?? pairs.get(key(a, b));
    if (known?.length) {
      for (const pair of known)
        if (from.has(pair.from) && to.has(pair.to)) publish(pair.from, pair.to);
    } else if (!known && from.size === 1 && to.size === 1) {
      publish([...from][0], [...to][0]);
    } else missing++;
  }
  // Placement uses property paths in references, not dependency edges alone.
  // Keep the original entry for source-line lookup and add only proven pairs.
  const references: NonNullable<Graph["references"]> = {};
  for (const [id, ref] of Object.entries(graph.references ?? {})) {
    references[id] = ref;
    if (ref.resolved_target_ids.length !== 1 || ref.status === "inactive")
      continue;
    const a = ref.source_entity,
      b = ref.resolved_target_ids[0];
    if (!groups.has(a) && !groups.has(b)) continue;
    const from = groups.get(a) ?? new Set([a]);
    const to = groups.get(b) ?? new Set([b]);
    const known =
      pairs.get(key(a, b)) ??
      (from.size === 1 && to.size === 1
        ? [{ from: [...from][0], to: [...to][0] }]
        : []);
    for (const pair of known) {
      if (!from.has(pair.from) || !to.has(pair.to)) continue;
      references[JSON.stringify([id, pair.from, pair.to])] = {
        ...ref,
        source_entity: pair.from,
        resolved_target_ids: [pair.to],
      };
    }
  }
  // A code operation has no per-instance selector of its own. Preserve
  // inference order because decisions use the original array index.
  function operation<T extends { from: string; to: string }>(op: T): T {
    if (!groups.has(op.from) && !groups.has(op.to)) return op;
    const from = groups.get(op.from) ?? new Set([op.from]);
    const to = groups.get(op.to) ?? new Set([op.to]);
    const known = pairs.get(key(op.from, op.to));
    if (from.size === 1 && to.size === 1) {
      const a = [...from][0],
        b = [...to][0];
      if (!known || known.some((p) => p.from === a && p.to === b))
        return { ...op, from: a, to: b };
    }
    if (from.size && to.size) missing++;
    return op;
  }
  const code_operations = (graph.code_operations ?? [])
    .map(operation)
    .filter((op) => nodes[op.from] && nodes[op.to]);
  const inferred = graph.inferred?.map(operation);
  const comparison: NonNullable<Graph["comparison"]> = [];
  for (const row of graph.comparison || []) {
    const members = groups.get(row.node);
    if (!members) comparison.push(row);
    else
      for (const instance of row.instances || []) {
        if (instance.tf_instance_id && members.has(instance.tf_instance_id))
          comparison.push({
            ...instance,
            node: instance.tf_instance_id,
            via: "plan",
          });
      }
  }
  return {
    ...graph,
    nodes,
    edges,
    references,
    code_operations,
    inferred,
    comparison,
    unmappedEdges: missing,
  };
}
