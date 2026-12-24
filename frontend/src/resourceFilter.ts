import type { Graph } from "./model";

export type Resource = Graph["nodes"][string];
export type ResourceFilter = { query: string; types: string[]; ids: string[] };
export const noFilter: ResourceFilter = { query: "", types: [], ids: [] };

export function matchesResource(node: Resource, term: string) {
  return (
    !term ||
    [node.repository, node.logical_id, node.type, node.annotation?.label]
      .join(" ")
      .toLowerCase()
      .includes(term)
  );
}

// The diagram and the list share exact selection rules but search different fields.
export function selectionMatcher(filter: ResourceFilter) {
  if (!filter.types.length && !filter.ids.length) return;
  const types = new Set(filter.types);
  const ids = new Set(filter.ids);
  return (node: Resource) =>
    (!types.size || types.has(node.type)) && (!ids.size || ids.has(node.id));
}

export function filterResources(nodes: Resource[], filter: ResourceFilter) {
  const term = filter.query.trim().toLowerCase();
  const matches = selectionMatcher(filter);
  if (!term && !matches) return nodes;
  return nodes.filter(
    (node) => (!matches || matches(node)) && matchesResource(node, term),
  );
}

export function typeCounts(nodes: Resource[]) {
  const counts = new Map<string, number>();
  for (const { type } of nodes) counts.set(type, (counts.get(type) || 0) + 1);
  return [...counts].sort(([a], [b]) => a.localeCompare(b));
}

export function toggleChoice(
  filter: ResourceFilter,
  key: "types" | "ids",
  value: string,
) {
  const selected = filter[key];
  return {
    ...filter,
    [key]: selected.includes(value)
      ? selected.filter((x) => x !== value)
      : [...selected, value],
  };
}
