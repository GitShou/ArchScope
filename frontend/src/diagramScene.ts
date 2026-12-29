import { groups, planLayout, type Layout } from "./layout";
import { tiers } from "./levels";
import { prepareView, type ViewOptions } from "./viewModel";
import { clear, type Edit } from "./editModel";
import { position } from "./position";
import type { Graph, Link } from "./model";
import {
  planEdits,
  diagramDiff,
  measureDiagram,
  type DiagramOp,
} from "./diagramProposal";

export function layoutSignature(
  graph: Graph,
  lines: Link[],
  mode: number,
  depth: number,
  placement?: Graph,
) {
  return JSON.stringify([
    groups(graph, placement),
    lines,
    depth <= 2 ? tiers(graph.nodes) : null,
    Object.fromEntries(
      Object.values(graph.nodes).map((n) => [
        n.id,
        n.manualGroup ? "" : n.type,
      ]),
    ),
    !!placement,
    mode,
  ]);
}

export async function calculateLayout(signature: string) {
  const [ids, connections, columns, types, physical, mode] =
    JSON.parse(signature);
  return planLayout(ids, connections, columns, types, physical, mode);
}

export type BeforeHide = { graph: Graph; lines: Link[] };

// Keep the original canvas, positions and bend points. Paths follow the indices
// of the original lines, including multiple routes between the same two cards.
export function visibleLayout(
  layout: Layout | undefined,
  graph: Graph,
  beforeHide?: BeforeHide,
): Layout | undefined {
  if (!layout || !beforeHide) return layout;
  const visible = (id: string) => Object.hasOwn(graph.nodes, id);
  const pos = Object.fromEntries(
    Object.entries(layout.pos).filter(([id]) => visible(id)),
  );
  const paths: Layout["paths"] = [];
  for (const [i, link] of beforeHide.lines.entries()) {
    if (!visible(link.a) || !visible(link.b)) continue;
    // ELK can omit a path. Preserve the corresponding gap in the visible set.
    if (layout.paths[i]) paths.push(layout.paths[i]);
    else paths.length++;
  }
  const cards = Object.values(pos);
  const hiddenNetworks = new Set(
    Object.values(beforeHide.graph.nodes)
      .filter((n) => !visible(n.id) && /^AWS::EC2::(VPC|Subnet)$/.test(n.type))
      .map((n) => n.logical_id),
  );
  const frames = layout.frames.flatMap((frame, i) => {
    if (
      !cards.some(
        ({ x, y }) =>
          x >= frame.x &&
          y >= frame.y &&
          x + 200 <= frame.x + frame.w &&
          y + 86 <= frame.y + frame.h,
      )
    )
      return [];
    // Keep occupied boundaries without reintroducing a hidden network's name
    // through its caption or a descendant's hierarchical frame ID.
    const redact =
      /^(VPC|Public|Private|Subnets?)$/.test(frame.kind) &&
      (hiddenNetworks.has(frame.label) ||
        (frame.kind === "Subnets" &&
          frame.label.split(" / ").some((s) => hiddenNetworks.has(s))));
    return [{ ...frame, id: "frame-" + i, label: redact ? "" : frame.label }];
  });
  return { w: layout.w, h: layout.h, pos, paths, frames };
}

export async function sceneFor(
  full: Graph,
  options: ViewOptions,
  edit: Edit,
  before?: {
    signature: string;
    base: Awaited<ReturnType<typeof calculateLayout>>;
  },
) {
  const view = prepareView(full, { ...options, edit });
  if (view.filtered?.summary)
    throw Error(
      "集約された図は調整できません。図の種類や詳細度を変更してください。",
    );
  const graph = view.subset ?? full;
  const { placement, lines, beforeHide } = view;
  const depth = options.depth;
  const layoutLines = beforeHide?.lines ?? lines;
  const signature = layoutSignature(
    beforeHide?.graph ?? graph,
    layoutLines,
    options.mode,
    depth,
    placement,
  );
  const base =
    before?.signature === signature
      ? before.base
      : await calculateLayout(signature);
  const pins =
    options.depth === 4
      ? edit.pins
      : (edit.levels?.[String(options.depth)] ?? clear.pins);
  const fullLayout = position(base, layoutLines, pins);
  const layout = visibleLayout(fullLayout, graph, beforeHide);
  if (!fullLayout || !layout || Object.keys(layout.pos).length === 0)
    throw Error("表示できるカードがありません。");
  return {
    graph,
    depth,
    placement,
    base,
    lines,
    layout,
    full: beforeHide && { layout: fullLayout, lines: layoutLines, edit },
    signature,
    edit,
    metrics: measureDiagram(layout, lines),
  };
}

export type Scene = Awaited<ReturnType<typeof sceneFor>>;

export async function previewOperations(
  graph: Graph,
  options: ViewOptions,
  before: Scene,
  selection: string[],
  operations: DiagramOp[],
) {
  const visibleSelection = selection.filter((id) =>
    Object.hasOwn(before.layout.pos, id),
  );
  const plan = planEdits(
    {
      edit: before.edit,
      level: options.depth,
      selection: visibleSelection,
      base: before.base,
      lines: before.full?.lines ?? before.lines,
    },
    operations,
  );
  if (plan.issues.length) throw Error(plan.issues.join("、"));
  const scene = await sceneFor(graph, options, plan.edit, before);
  const delta = diagramDiff(before, scene, options.depth);
  // Folding a group can change the automatic layout, even if the pin dictionary
  // stayed untouched. Revalidate the rendered result, including hidden members.
  const allowed = new Set(visibleSelection);
  const checks = [delta];
  if (before.full || scene.full)
    checks.push(
      diagramDiff(before.full ?? before, scene.full ?? scene, options.depth),
    );
  const unlocked = new Set(
    operations.flatMap((op) => (op.kind === "unpin" ? op.ids : [])),
  );
  const revealing = new Set<string>();
  const folding = new Set<string>();
  for (const op of operations) {
    if (op.kind === "collapse" || (op.kind === "group" && op.closed)) {
      revealing.add(op.id);
      for (const id of op.ids) folding.add(id);
    }
    if (op.kind === "expand") {
      folding.add(op.id);
      const old = before.edit.groups?.find((group) => group.id === op.id);
      for (const id of old?.members ?? []) revealing.add(id);
    }
  }
  if (
    checks.some(
      (check) =>
        check.moved.some((id) => !allowed.has(id)) ||
        check.hidden.some((id) => !allowed.has(id) || !folding.has(id)) ||
        check.shown.some((id) => !revealing.has(id)),
    )
  ) {
    throw Error(
      "再配置で対象外のカードの位置や表示が変わります。対象範囲を見直してください。",
    );
  }
  const affected = new Set([...allowed, ...revealing]);
  if (
    checks.some((check) =>
      [...check.lost, ...check.added, ...check.redirected].some(
        (line) => !affected.has(line.a) && !affected.has(line.b),
      ),
    )
  )
    throw Error(
      "再配置で対象外のカード間の接続が変わります。対象範囲を見直してください。",
    );
  const pins =
    options.depth === 4
      ? plan.edit.pins
      : (plan.edit.levels?.[String(options.depth)] ?? {});
  const oldPins =
    options.depth === 4
      ? before.edit.pins
      : (before.edit.levels?.[String(options.depth)] ?? {});
  if (delta.released.some((id) => !unlocked.has(id)))
    throw Error("固定の解除が指定されていません。");
  for (const [id, pin] of Object.entries(pins)) {
    const actual = scene.layout.pos[id];
    const previous = before.layout.pos[id];
    // Existing pins rejected by the renderer must keep their visible position.
    const expected =
      previous && Object.hasOwn(oldPins, id) && !unlocked.has(id)
        ? previous
        : pin;
    if (
      (!actual && previous) ||
      (actual && (actual.x !== expected.x || actual.y !== expected.y))
    ) {
      throw Error(
        "固定位置を保てません。枠と重なりを確認するか、対象カードの固定を先に解除してください。",
      );
    }
  }
  if (
    !delta.groups.length &&
    !delta.released.length &&
    !delta.fixed.length &&
    Object.entries(pins).every(
      ([id, p]) => oldPins[id]?.x === p.x && oldPins[id]?.y === p.y,
    )
  )
    throw Error(
      "配置、固定、グループに変更がありません。対象や操作を見直してください。",
    );
  return { scene, delta, operations };
}
