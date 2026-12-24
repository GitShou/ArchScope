import { clear, type Edit } from "./editModel";
import { instanceGraph } from "./instances";
import type { Graph } from "./model";
import { noFilter } from "./resourceFilter";
import { project, type Level } from "./share";
import {
  localGraph,
  sharedSnapshot,
  type Snapshot,
  type View,
} from "./standalone";
import { prepareView } from "./viewModel";

type Input = {
  graph: Graph;
  mode: number;
  depth: number;
  level: Level;
  repository?: string;
  instances?: boolean;
  edit?: Edit;
  roles?: Record<string, string>;
};

export function cliSnapshot({
  graph,
  mode,
  depth,
  level,
  repository = "",
  instances = false,
  edit = clear,
  roles = {},
}: Input): Snapshot {
  // Earlier saved diagrams don't bind an AWS destination. An implicit first
  // target can produce a different set of changes than the author saw.
  if (mode === 9 && (graph.targets?.length ?? 0) > 1)
    throw Error("ambiguous AWS comparison");
  const selected = graph.targets?.[0];
  const source = selected
    ? { ...graph, comparison: selected.comparison }
    : graph;
  const g = instances ? instanceGraph(source) : source;
  const view: View = {
    mode,
    depth,
    repository,
    edit,
    dep:
      !!Object.keys(g.nested_templates || {}).length ||
      g.edges.some((e) => e.rule_id === "terraform.expression"),
    inactive: false,
    stacks: true,
    stack: "",
    narrow: "",
    nearby: false,
    inferred: true,
    targetIndex: 0,
    sel: "",
  };
  const visible = prepareView(g, {
    ...view,
    diagram: true,
    depth,
    filter: noFilter,
    selection: "",
  });
  if (!visible.nodes.length) throw Error("empty view");
  if (level === "local") {
    const output = localGraph(g);
    for (const [id, label] of Object.entries(roles)) {
      if (Object.hasOwn(output.nodes, id))
        output.nodes[id].annotation = { label, note: "" };
    }
    return { dark: false, graph: output, view };
  }

  // Perform all real filtering before redaction. The resulting shared viewer
  // can only regroup this visible subset. Never include the original edit,
  // role names, repository selection, resource IDs or omitted cards.
  const projection = project(visible.nodes, visible.lines, level);
  const snapshot = sharedSnapshot(projection, false, graph.metadata?.partial);
  const positions = depth === 4 ? edit.pins : edit.levels?.[String(depth)];
  const pins: Edit["pins"] = {};
  visible.nodes.forEach((n, i) => {
    const point = positions?.[n.id];
    if (point) pins[projection.nodes[i].id] = { x: point.x, y: point.y };
  });
  // The shared viewer's Lv.4 means the exact approved projection. Initially
  // regrouping it at the source depth would merge peers and lose pins.
  snapshot.view = {
    ...view,
    mode: 0,
    depth: 4,
    repository: "",
    dep: false,
    edit: { ...clear, pins },
  };
  return snapshot;
}
