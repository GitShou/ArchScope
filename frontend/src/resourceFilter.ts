import type { Graph } from "./main";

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

export function filterResources(nodes: Resource[], filter: ResourceFilter) {
  const term = filter.query.trim().toLowerCase();
  const types = new Set(filter.types);
  const ids = new Set(filter.ids);
  if (!term && !types.size && !ids.size) return nodes;
  return nodes.filter(
    (node) =>
      (!types.size || types.has(node.type)) &&
      (!ids.size || ids.has(node.id)) &&
      matchesResource(node, term),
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
