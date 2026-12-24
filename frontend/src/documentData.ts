import { links } from "./relations";
import type { DiagramVersion } from "./DiagramWorkspace";
import type { Graph, Link } from "./model";
import type { Pos } from "./editModel";
import { project, type Level } from "./share";

const statuses: Record<string, string> = {
  present: "存在確認",
  changed: "設定変更",
  unknown: "判定不能",
  not_found: "指定IDなし",
};
type Verification = NonNullable<Graph["comparison"]>[number];
function detail(item: Verification | undefined, local: boolean) {
  if (!item) return {};
  const status = statuses[item.status] ?? "判定不能";
  if (!local) return {};
  const entries = item.instances?.length ? item.instances : [item];
  const changes = entries.flatMap((r, i) => {
    const instance =
      r.id || ("tf_instance_id" in r && r.tf_instance_id) || String(i + 1);
    const changed = Object.entries(r.changes).map(([key, v]) => ({
      instance,
      key,
      design: String(v.design),
      actual: String(v.actual),
    }));
    if (changed.length || r.status === "present") return changed;
    return [
      {
        instance,
        key: "照合",
        design: "",
        actual: statuses[r.status] ?? "判定不能",
      },
    ];
  });
  return { status, changes };
}
export function drawing(
  graph: Graph,
  nodes: Graph["nodes"][string][],
  lines: Link[],
  level: Level,
  title: string,
  depth: number,
  pos?: Record<string, Pos>,
  version?: DiagramVersion,
) {
  if (!nodes.length) throw Error("出力するリソースがありません");
  const projected = project(nodes, lines, level);
  const results = new Map(graph.comparison?.map((r) => [r.node, r]));
  const saved = version && {
    view_key: version.view_key,
    diagram: version.diagram,
    repository: version.repository,
    mode: version.mode,
    instances: version.instances,
    revision: version.revision,
    context: version.context,
  };
  return {
    title: level === "local" ? title : version ? "保存済み構成図" : "構成図",
    depth,
    saved,
    edges: projected.edges,
    nodes: projected.nodes.map((n, i) => {
      const id = nodes[i].id;
      const point = pos?.[id] ?? {
        x: (i % 5) * 230,
        y: Math.floor(i / 5) * 112,
      };
      return {
        ...n,
        x: point.x,
        y: point.y,
        ...detail(results.get(id), level === "local"),
      };
    }),
  };
}
export type Drawing = ReturnType<typeof drawing>;
export function listLinks(
  graph: Graph,
  nodes: Graph["nodes"][string][],
): Link[] {
  const visible = new Set(nodes.map((n) => n.id));
  return links(graph, true)
    .filter((e) => visible.has(e.a) && visible.has(e.b))
    .flatMap((e) => e.parts ?? [e]);
}
