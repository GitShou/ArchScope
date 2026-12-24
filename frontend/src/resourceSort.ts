import type { Resource } from "./resourceFilter";

export type ResourceSort = {
  column: "name" | "type";
  direction: "ascending" | "descending";
};

export const defaultResourceSort: ResourceSort = {
  column: "type",
  direction: "ascending",
};

export function nextResourceSort(
  current: ResourceSort,
  column: ResourceSort["column"],
): ResourceSort {
  return {
    column,
    direction:
      current.column === column && current.direction === "ascending"
        ? "descending"
        : "ascending",
  };
}

const { compare } = new Intl.Collator("ja", {
  numeric: true,
  sensitivity: "accent",
});

export function resourceName(node: Resource) {
  return node.annotation?.label || node.logical_id;
}

function resourceType(node: Resource) {
  return node.type;
}

export function sortResources(nodes: readonly Resource[], sort: ResourceSort) {
  const order = sort.direction === "ascending" ? 1 : -1;
  const primary = sort.column === "type" ? resourceType : resourceName;
  const secondary = sort.column === "type" ? resourceName : resourceType;
  // Only reverse the chosen column. Keep names in ascending order within a type.
  return [...nodes].sort(
    (a, b) =>
      order * compare(primary(a), primary(b)) ||
      compare(secondary(a), secondary(b)) ||
      compare(a.repository ?? "", b.repository ?? "") ||
      compare(a.stack_id ?? "", b.stack_id ?? "") ||
      compare(a.logical_id, b.logical_id) ||
      compare(a.id, b.id) ||
      (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
  );
}
