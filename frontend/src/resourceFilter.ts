import type { Graph } from "./model";

export type Resource = Graph["nodes"][string] & {
  groupedTypes?: string[];
};
export type ResourceFilter = {
  query: string;
  types: string[];
  ids: string[];
  excludedServices?: string[];
};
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

export type ChoiceKey = "types" | "ids" | "excludedServices";

export function serviceOf(type: string) {
  const [provider, service] = type.split("::");
  return provider === "AWS" && service
    ? service
    : service
      ? provider + "::" + service
      : provider;
}

// Service checkboxes represent visibility. The initial empty exclusion set shows everything.
export function chooseCandidates(
  filter: ResourceFilter,
  key: ChoiceKey,
  values: string[],
  check: boolean,
) {
  const selected = new Set(filter[key]);
  const add = key === "excludedServices" ? !check : check;
  for (const value of values) {
    if (add) selected.add(value);
    else selected.delete(value);
  }
  return { ...filter, [key]: [...selected] };
}

export function filterCount(filter: ResourceFilter) {
  return (
    filter.types.length +
    filter.ids.length +
    (filter.excludedServices?.length ?? 0)
  );
}

// The diagram and the list share exact selection rules but search different fields.
export function selectionMatcher(filter: ResourceFilter) {
  if (!filterCount(filter)) return;
  const types = new Set(filter.types);
  const ids = new Set(filter.ids);
  const excluded = new Set(filter.excludedServices);
  const allowsService = (node: Resource) =>
    !excluded.size || !excluded.has(serviceOf(node.type));
  return Object.assign(
    (node: Resource) =>
      allowsService(node) &&
      (!types.size || types.has(node.type)) &&
      (!ids.size || ids.has(node.id)),
    { allowsService },
  );
}

export function filterResources(nodes: Resource[], filter: ResourceFilter) {
  const term = filter.query.trim().toLowerCase();
  const matches = selectionMatcher(filter);
  if (!term && !matches) return nodes;
  return nodes.filter(
    (node) => (!matches || matches(node)) && matchesResource(node, term),
  );
}

export function typeCounts(nodes: Resource[], services = false) {
  const counts = new Map<string, number>();
  function count(type: string) {
    const key = services ? serviceOf(type) : type;
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  for (const { type, groupedTypes } of nodes) {
    count(type);
    // Folded cards have no separate name/type choices for their members.
    // Service visibility still controls the connections of each member.
    if (services) groupedTypes?.forEach(count);
  }
  return [...counts].sort(([a], [b]) => a.localeCompare(b));
}

export function toggleChoice(
  filter: ResourceFilter,
  key: ChoiceKey,
  value: string,
) {
  const selected = filter[key] ?? [];
  return {
    ...filter,
    [key]: selected.includes(value)
      ? selected.filter((x) => x !== value)
      : [...selected, value],
  };
}
