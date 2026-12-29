import { noFilter, type ResourceFilter } from "./resourceFilter";
import { defaultResourceSort, type ResourceSort } from "./resourceSort";
import type { SourceStep } from "./sourceAnalysis";
import type { View } from "./standalone";
import type { ViewOptions } from "./viewModel";

type Workspace = {
  mode: number;
  choice?: number;
  repository: string;
  stack: string;
  expandTF: boolean;
  hide: ResourceFilter;
  focusFilter: ResourceFilter;
  nearby: boolean;
  selection: string;
  extraCards: string[];
  rowSelection: string;
  listSort: ResourceSort;
  listFilter: ResourceFilter;
  sourceSite?: SourceStep;
};

function selected(id = "", extraCards: string[] = []) {
  return { selection: id, rowSelection: id, extraCards };
}

// Projects open on their own page. A history change within a project keeps
// display preferences, while a new page starts with only its embedded view.
export function initialWorkspace(view?: View): Workspace {
  const saved: Partial<View> = view ?? {};
  return {
    ...selected(saved.sel),
    mode: saved.mode ?? 0,
    choice: saved.depth,
    repository: saved.repository ?? "",
    stack: saved.stack ?? "",
    expandTF: saved.expandTF ?? false,
    hide: saved.hide ?? noFilter,
    nearby: saved.nearby ?? false,
    focusFilter: {
      excludedServices: saved.excludedServices ?? [],
      query: saved.narrow ?? "",
      types: saved.resourceTypes ?? [],
      ids: saved.resourceIds ?? [],
    },
    listFilter: noFilter,
    listSort: defaultResourceSort,
  };
}

type Destination = Pick<
  ViewOptions,
  "mode" | "depth" | "repository" | "stack" | "filter" | "nearby"
>;
type Navigation =
  | { type: "diagram"; mode: number }
  | { type: "depth"; depth: number }
  | { type: "stack"; stack: string }
  | { type: "history" }
  | { type: "repository"; repository: string; stackOwner?: string }
  | { type: "instances"; expand: boolean }
  | { type: "resource"; id: string; target: Destination; individual: boolean }
  | { type: "details"; id: string; repository?: string; step?: SourceStep }
  | { type: "adjust" }
  | { type: "member"; id: string; isolate: boolean };

type Action =
  | Navigation
  | { type: "visibility"; filter: ResourceFilter }
  | { type: "filter"; filter: ResourceFilter }
  | { type: "sort"; sort: ResourceSort; activeRow: string }
  | { type: "pick"; id: string; extra?: string[] }
  | { type: "clearExtra" }
  | { type: "clearFocus" }
  | { type: "nearby"; include: boolean };

// This policy affects temporary visibility only. Persistent edits and
// filters in the separate connection dialog never enter the reducer.
function keepHidden(state: Workspace, action: Navigation) {
  switch (action.type) {
    case "diagram":
    case "depth":
    case "stack":
      return true;
    case "details":
      return !state.repository || state.repository === action.repository;
    case "repository":
    case "history":
    case "instances":
    case "resource":
    case "adjust":
    case "member":
      return false;
  }
}

function queryOnly(filter: ResourceFilter) {
  return { ...noFilter, query: filter.query };
}

function navigate(s: Workspace, action: Navigation): Partial<Workspace> {
  switch (action.type) {
    case "diagram":
      return { mode: action.mode };
    case "depth":
      return { choice: action.depth, ...selected() };
    case "stack":
      return { stack: action.stack, ...selected() };
    case "history":
      return {
        repository: "",
        stack: "",
        sourceSite: undefined,
        listFilter: noFilter,
        focusFilter: noFilter,
        ...selected(),
      };
    case "repository":
      return {
        repository: action.repository,
        stack:
          action.repository && action.repository !== action.stackOwner
            ? ""
            : s.stack,
        listFilter: queryOnly(s.listFilter),
        focusFilter: noFilter,
        ...selected(),
      };
    case "instances":
      return {
        expandTF: action.expand,
        choice: 4,
        focusFilter: noFilter,
        ...selected(),
      };
    case "resource": {
      const { target } = action;
      return {
        repository: target.repository,
        stack: target.stack,
        mode: target.mode,
        choice: target.depth,
        expandTF: action.individual,
        nearby: target.nearby,
        focusFilter: target.filter,
        listFilter:
          s.repository === target.repository
            ? s.listFilter
            : queryOnly(s.listFilter),
        ...selected(action.id),
      };
    }
    case "details":
      return {
        ...(s.repository && s.repository !== action.repository
          ? { repository: "", focusFilter: noFilter }
          : {}),
        listFilter: { ...noFilter, ids: [action.id] },
        sourceSite: action.step,
        rowSelection: action.id,
      };
    case "adjust":
      return {
        mode: 0,
        choice: 2,
        repository: "",
        stack: "",
        focusFilter: noFilter,
        ...selected(),
      };
    case "member":
      return {
        choice: 4,
        ...(action.isolate
          ? { nearby: false, focusFilter: { ...noFilter, ids: [action.id] } }
          : {}),
        ...selected(action.id),
      };
  }
}

export function workspaceNavigation(s: Workspace, action: Action): Workspace {
  switch (action.type) {
    case "visibility":
      return { ...s, hide: action.filter };
    case "filter":
      return { ...s, listFilter: action.filter };
    case "sort":
      // A fallback row in the list must not select a diagram card.
      return { ...s, listSort: action.sort, rowSelection: action.activeRow };
    case "pick":
      return { ...s, ...selected(action.id, action.extra) };
    case "clearExtra":
      return s.extraCards.length ? { ...s, extraCards: [] } : s;
    case "clearFocus":
      return { ...s, focusFilter: noFilter };
    case "nearby":
      return { ...s, nearby: action.include };
    default:
      return {
        ...s,
        ...navigate(s, action),
        hide: keepHidden(s, action) ? s.hide : noFilter,
      };
  }
}
