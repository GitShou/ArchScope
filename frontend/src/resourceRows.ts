import {
  filterResources,
  type Resource,
  type ResourceFilter,
} from "./resourceFilter";
import {
  defaultResourceSort,
  sortResources,
  type ResourceSort,
} from "./resourceSort";

// List exports assign IDs in the initial display order, independently of
// later column clicks. The preview and the document must use the same array.
export function resourceRows(nodes: Resource[], filter: ResourceFilter) {
  const matches = filterResources(nodes, filter);
  const exportRows = sortResources(matches, defaultResourceSort);
  return {
    exportRows,
    display(sort: ResourceSort) {
      return sort.column === defaultResourceSort.column &&
        sort.direction === defaultResourceSort.direction
        ? exportRows
        : sortResources(matches, sort);
    },
  };
}
