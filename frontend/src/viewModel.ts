import type { Graph, Link } from "./model";
import { applyEdits, isMuted, type Edit } from "./editModel";
import { combine, links } from "./relations";
import { detail, sharedDetail } from "./levels";
import { physicalView } from "./physical";
import { visible, matching, aggregateOverview } from "./views";
import {
  selectionMatcher,
  serviceOf,
  filterCount,
  noFilter,
  type ResourceFilter,
} from "./resourceFilter";

export type ViewOptions = {
  diagram: boolean;
  mode: number;
  depth: number;
  repository: string;
  stacks: boolean;
  stack: string;
  inactive: boolean;
  inferred: boolean;
  dep: boolean;
  nearby: boolean;
  selection: string;
  edit: Edit;
  // Targeted navigation (e.g. opening a member of a large overview).
  filter: ResourceFilter;
  // Temporary visibility applies only to cards in the finished diagram.
  hide?: ResourceFilter;
  sharedLinks?: Link[];
};

// Keep the view's original set of cards when hiding a connection. A previously
// hidden edge may now be part of a combined label after toggling dependencies.
function remainingConnections(lines: Link[], keys: string[]) {
  if (!keys.length) return lines;
  const muted = new Set(keys);
  return lines.flatMap((line) => {
    if (!line.parts) return line;
    if (isMuted(muted, line)) return [];
    const parts = line.parts.filter((part) => !isMuted(muted, part));
    return parts.length === line.parts.length ? line : combine(parts, true);
  });
}

export function prepareView(g: Graph | undefined, options: ViewOptions) {
  const {
    diagram,
    mode,
    depth,
    repository,
    stacks,
    stack,
    inactive,
    inferred,
    dep,
    nearby,
    selection,
    edit,
    filter,
    sharedLinks,
  } = options;
  const repoNodes = Object.values(g?.nodes || {}).filter(
    (n) =>
      (!repository || n.repository === repository) &&
      (!diagram ||
        !g?.cfn ||
        ((inactive || n.state !== "false") &&
          (!stack || n.stack_id === stack))),
  );
  const source =
    g && (repository || g.cfn)
      ? {
          ...g,
          stackGroups: stacks,
          nodes: Object.fromEntries(repoNodes.map((n) => [n.id, n])),
        }
      : g;
  const matchesSelection = selectionMatcher(filter);
  const filtering = diagram && (!!filter.query.trim() || !!matchesSelection);
  const hidden = new Set(edit.hidden);
  const physical = diagram && !sharedLinks && depth === 3 && mode <= 1;
  const placement =
    physical && source
      ? {
          ...source,
          omitEmptyNetworks: filtering,
          nodes: Object.fromEntries(
            Object.entries(source.nodes).filter(([id]) => !hidden.has(id)),
          ),
        }
      : undefined;
  const viewSource = placement
    ? physicalView(placement, mode === 0 ? "system" : "aws")
    : source;
  const initialView =
    viewSource &&
    visible(
      viewSource,
      sharedLinks ??
        links(viewSource, dep).filter((x) => inferred || !x.inferred),
      diagram ? mode : 0,
      selection,
    );
  const directSearch = !!(
    filter.ids.length ||
    filter.types.length ||
    filter.query.trim()
  );
  // Match after folding manual groups, including explicitly searched settings,
  // but keep physical routes separate from configuration references.
  if (placement && initialView && directSearch)
    initialView.nodes = visible(placement, [], mode, selection).nodes;
  const filterFolded =
    filter.excludedServices?.length &&
    edit.groups?.some((group) => group.closed)
      ? matchesSelection?.allowsService
      : undefined;
  const edited =
    initialView && source && diagram
      ? applyEdits(
          { ...source, nodes: initialView.nodes },
          source.cfn
            ? remainingConnections(initialView.lines, edit.muted)
            : initialView.lines,
          edit,
          filterFolded,
        )
      : initialView;
  // Match original IDs and names before aggregating, then render at the
  // selected detail level. The same projection feeds the canvas and exports.
  const matched =
    edited && diagram
      ? matching(edited, filter.query, nearby, matchesSelection)
      : undefined;
  const reduced =
    matched &&
    (placement
      ? { ...matched, members: {} as Record<string, string[]> }
      : sharedLinks
        ? sharedDetail(matched, depth)
        : detail(matched, depth, directSearch));
  const filtered = reduced
    ? aggregateOverview(reduced)
    : edited && {
        ...edited,
        summary: false,
        total: Object.keys(edited.nodes).length,
      };
  // Hide only after projection, manual grouping and the 250-card threshold.
  // Retain original membership and choices, then arrange the visible graph.
  const original =
    source && filtered ? { ...source, nodes: filtered.nodes } : source;
  const shown = original
    ? applyVisibility(
        original,
        filtered?.lines ?? [],
        diagram ? options.hide : undefined,
      )
    : undefined;
  const members =
    filtered && "members" in filtered ? filtered.members : undefined;
  return {
    repoNodes,
    filtering,
    hidden,
    placement,
    edited,
    diagramCandidates: diagram ? (shown?.all ?? []) : [],
    beforeHide: shown?.beforeHide,
    filtered,
    subset: shown?.subset,
    nodes: shown?.nodes ?? [],
    lines: shown?.lines ?? [],
    members,
  };
}

// Resolve traversal and membership first. Only visible endpoints enter layout.
export function applyVisibility(
  original: Graph,
  originalLines: Link[],
  hide?: ResourceFilter,
) {
  const all = Object.values(original.nodes);
  let nodes = all;
  if (hide && filterCount(hide)) {
    const ids = new Set(hide.ids);
    const types = new Set(hide.types);
    const services = new Set(hide.excludedServices);
    nodes = all.filter(
      (n) =>
        !ids.has(n.id) &&
        !types.has(n.type) &&
        !services.has(serviceOf(n.type)),
    );
  }
  if (nodes.length === all.length)
    return {
      all,
      nodes,
      subset: original,
      lines: originalLines,
      beforeHide: undefined,
    };
  const subset = {
    ...original,
    nodes: Object.fromEntries(nodes.map((n) => [n.id, n])),
  };
  const lines = originalLines.filter(
    (l) => Object.hasOwn(subset.nodes, l.a) && Object.hasOwn(subset.nodes, l.b),
  );
  return {
    all,
    nodes,
    subset,
    lines,
    beforeHide: { graph: original, lines: originalLines },
  };
}

// Resolve the destination before changing tabs. Reading another scope never mutates it.
export function destination(
  g: Graph,
  id: string,
  options: ViewOptions,
  read: (mode: number, repository: string) => Edit | undefined,
) {
  const target = g.nodes[id];
  if (!target) return { error: "この解析結果に対象のリソースがありません。" };
  const repository =
    target.repository === options.repository ? options.repository : "";
  const stack = target.stack_id === options.stack ? options.stack : "";
  const inactive = options.inactive || (!!g.cfn && target.state === "false");
  for (const mode of options.mode === 0 ? [0] : [options.mode, 0]) {
    const edit = read(mode, repository);
    if (!edit) return { error: "移動先の保存済みの編集を読み込めません。" };
    if (edit.hidden.includes(id))
      return {
        error:
          "対象は構成図で非表示になっています。「図を編集」から非表示を解除してください。",
      };
    if (
      edit.groups?.some((group) => group.closed && group.members.includes(id))
    )
      return {
        error:
          "対象を含むグループが折りたたまれています。「図を編集」から展開してください。",
      };
    const next = {
      ...options,
      diagram: true,
      mode,
      edit,
      depth: 4,
      repository,
      stack,
      inactive,
      selection: id,
      filter: noFilter,
      hide: noFilter,
    };
    const { edited, filtered } = prepareView(g, next);
    if (!edited?.nodes[id]) continue;
    return filtered?.summary
      ? { ...next, filter: { ...noFilter, ids: [id] }, nearby: false }
      : next;
  }
  return { error: "構成図に対象のリソースを表示できません。" };
}
