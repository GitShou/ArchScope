import { groupCards, linkKey, type Edit, type Pos } from "./editModel";
import type { Layout } from "./layout";
import type { Link } from "./model";
import { position } from "./position";

export { measureDiagram } from "./diagramMetrics";

export type DiagramOp = { ids: string[] } & (
  | { kind: "move"; dx: number; dy: number }
  | { kind: "align" | "distribute"; axis: "x" | "y" }
  | { kind: "pin" | "unpin" }
  | { kind: "group"; id: string; name: string; closed?: boolean }
  | { kind: "collapse" | "expand"; id: string }
);

type Plan = {
  edit: Edit;
  level: number;
  selection: string[];
  base: Layout;
  lines: Link[];
};

const pinsAt = (edit: Edit, level: number): Record<string, Pos> =>
  level === 4 ? edit.pins : (edit.levels?.[level] ?? {});

function same(a: Pos, b: Pos) {
  return Math.abs(a.x - b.x) < 1e-7 && Math.abs(a.y - b.y) < 1e-7;
}

function placement(
  op: DiagramOp,
  pos: Layout["pos"],
): Record<string, Pos> | string {
  const { ids } = op;
  if (op.kind === "move") {
    if (!Number.isFinite(op.dx) || !Number.isFinite(op.dy))
      return "移動量に有限の数値を指定してください。";
    return Object.fromEntries(
      ids.map((id) => [id, { x: pos[id].x + op.dx, y: pos[id].y + op.dy }]),
    );
  }
  if (op.kind === "pin")
    return Object.fromEntries(ids.map((id) => [id, { ...pos[id] }]));
  if (op.kind !== "align" && op.kind !== "distribute")
    return "対応していない操作です。";
  const { axis } = op;
  if (axis !== "x" && axis !== "y") return "配置する方向を選び直してください。";
  const spread = op.kind === "distribute";
  if (ids.length < (spread ? 3 : 2))
    return spread
      ? "均等配置には3枚以上必要です。"
      : "整列には2枚以上必要です。";
  const order = spread
    ? [...ids].sort((a, b) => pos[a][axis] - pos[b][axis])
    : ids;
  const origin = pos[order[0]][axis];
  const gap = spread
    ? (pos[order[order.length - 1]][axis] - origin) / (order.length - 1)
    : 0;
  return Object.fromEntries(
    order.map((id, i) => [id, { ...pos[id], [axis]: origin + gap * i }]),
  );
}

// Recompute from the saved edit for each subset of operations. A constraint failure
// invalidates the whole proposal, including any earlier steps that succeeded.
export function planEdits(
  { edit, level, selection, base, lines }: Plan,
  ops: DiagramOp[],
) {
  const fail = (step: number, reason: string) => ({
    edit,
    issues: [String(step + 1) + "件目　" + reason],
  });
  if (![1, 2, 3, 4].includes(level))
    return fail(0, "詳細度を選び直してください。");
  const allowed = new Set(selection);
  const active = pinsAt(edit, level);
  const pins = { ...active };
  // Calculated coordinates are persisted as pins too, but remain movable until
  // the user issues an explicit pin inside this proposal.
  const locked = new Set(Object.keys(active));
  const anotherLevel = [1, 2, 3, 4]
    .filter((k) => k !== level)
    .map((k) => pinsAt(edit, k));
  const protectedCard = (id: string) =>
    locked.has(id) || anotherLevel.some((row) => Object.hasOwn(row, id));
  let displayed = position(base, lines, active)!.pos;
  let groups = edit.groups;
  const hidden = new Set(edit.hidden);
  for (const group of groups ?? [])
    if (group.closed) for (const id of group.members) hidden.add(id);
  let changedPins = false;
  for (const [i, op] of ops.entries()) {
    const ids = new Set(op.ids);
    if (
      !ids.size ||
      ids.size !== op.ids.length ||
      op.ids.some(
        (id) =>
          !allowed.has(id) ||
          !Object.hasOwn(displayed, id) ||
          hidden.has(id) ||
          /^(?:summary:|aggregate:)/.test(id) ||
          ["__proto__", "prototype", "constructor"].includes(id),
      )
    )
      return fail(
        i,
        "選択中の個別カードを指定してください。自動集約・非表示・選択外のカードは変更できません。",
      );

    if (op.kind === "group") {
      const name = op.name.trim();
      if (
        !/^group-[a-f0-9-]+$/.test(op.id) ||
        op.id.length > 1024 ||
        name.length > 40 ||
        groups?.some((g) => g.id === op.id) ||
        Object.hasOwn(base.pos, op.id) ||
        hidden.has(op.id) ||
        protectedCard(op.id)
      )
        return fail(
          i,
          "新しいグループ ID と40文字以内の名前を指定してください。",
        );
      if (op.ids.some(protectedCard))
        return fail(
          i,
          "グループ化の前に、対象カードの固定を各詳細度で解除してください。",
        );
      const next = groupCards({ ...edit, groups }, op.ids, name, op.id);
      if (!next)
        return fail(
          i,
          "未使用の名前と未所属のカードを2枚以上指定してください。",
        );
      groups = next;
      if (op.closed) {
        groups[groups.length - 1] = {
          ...groups[groups.length - 1],
          closed: true,
        };
        for (const id of ids) hidden.add(id);
      }
      continue;
    }
    if (op.kind === "collapse" || op.kind === "expand") {
      const group = groups?.find((g) => g.id === op.id);
      const close = op.kind === "collapse";
      if (
        !group ||
        group.closed === close ||
        (close
          ? group.members.length !== ids.size ||
            !group.members.every((id) => ids.has(id))
          : ids.size !== 1 || !ids.has(group.id))
      )
        return fail(
          i,
          close
            ? "展開中のグループの全メンバーを選択してください。"
            : "折りたたまれたグループを選択してください。",
        );
      if (op.ids.some(protectedCard))
        return fail(
          i,
          "非表示になるカードに固定位置があります。先に該当する詳細度で固定を解除してください。",
        );
      groups = groups!.map((g) => (g === group ? { ...g, closed: close } : g));
      for (const id of ids) hidden.add(id);
      continue;
    }

    const targets = op.kind === "unpin" ? {} : placement(op, displayed);
    if (typeof targets === "string") return fail(i, targets);
    for (const id of ids) {
      if (op.kind === "unpin") {
        if (Object.hasOwn(pins, id)) changedPins = true;
        delete pins[id];
        locked.delete(id);
        continue;
      }
      const target = targets[id];
      if (locked.has(id)) {
        if (!same(displayed[id], target))
          return fail(
            i,
            "固定中のカードは移動できません。先に固定を解除してください。",
          );
        continue;
      }
      if (op.kind === "pin") locked.add(id);
      else if (same(displayed[id], target)) continue;
      changedPins = true;
      pins[id] = target;
    }
    const actual = position(base, lines, pins)!.pos;
    // This also catches old rejected pins reactivating when a slot is vacated.
    for (const id of Object.keys(displayed)) {
      if (!ids.has(id) && !same(displayed[id], actual[id]))
        return fail(i, "対象外のカードの表示位置が変わるため適用できません。");
      if (ids.has(id) && op.kind !== "unpin" && !same(targets[id], actual[id]))
        return fail(i, "カードが重なるか、配置できる枠を越えています。");
    }
    displayed = actual;
  }
  let result = edit;
  if (changedPins)
    result =
      level === 4
        ? { ...edit, pins }
        : { ...edit, levels: { ...edit.levels, [level]: pins } };
  if (groups !== edit.groups) result = { ...result, groups };
  return { edit: result, issues: [] as string[] };
}

type Snapshot = { layout: Layout; lines: Link[]; edit: Edit };

// Group endpoints can replace the original IDs while retaining linkKey. Expand
// each combined line into the actual relationships, preserving repeated evidence.
function connections(lines: Link[]) {
  const all = new Map<string, { line: Link; a: string; b: string }[]>();
  for (const visible of lines) {
    for (const part of visible.parts ?? [visible]) {
      const key = linkKey(part);
      let line = part;
      if (part.editKey) {
        const [a, b] = JSON.parse(part.editKey);
        line = { ...part, a, b };
      }
      if (!all.has(key)) all.set(key, []);
      all.get(key)!.push({ line, a: visible.a, b: visible.b });
    }
  }
  return all;
}

export function diagramDiff(before: Snapshot, after: Snapshot, level: number) {
  const a = before.layout.pos,
    b = after.layout.pos;
  const oldPins = pinsAt(before.edit, level),
    nextPins = pinsAt(after.edit, level);
  const original = connections(before.lines),
    remaining = connections(after.lines);
  const lost: Link[] = [],
    redirected: Link[] = [];
  for (const [key, edges] of original) {
    for (const edge of edges) {
      const next = remaining.get(key)?.pop();
      if (!next) lost.push(edge.line);
      else if (edge.a !== next.a || edge.b !== next.b)
        redirected.push(edge.line);
    }
  }
  const oldGroups = new Map(before.edit.groups?.map((g) => [g.id, g]));
  const newGroups = new Map(after.edit.groups?.map((g) => [g.id, g]));
  const groups = [...new Set([...oldGroups.keys(), ...newGroups.keys()])]
    .filter(
      (id) =>
        JSON.stringify(oldGroups.get(id)) !== JSON.stringify(newGroups.get(id)),
    )
    .map((id) => (newGroups.get(id) ?? oldGroups.get(id))!.name);
  const shared = ({ hidden, muted, added, external }: Edit) =>
    JSON.stringify([hidden, muted, added, external ?? {}]);
  return {
    moved: Object.keys(a).filter(
      (id) => Object.hasOwn(b, id) && !same(a[id], b[id]),
    ),
    hidden: Object.keys(a).filter((id) => !Object.hasOwn(b, id)),
    shown: Object.keys(b).filter((id) => !Object.hasOwn(a, id)),
    fixed: Object.keys(nextPins).filter((id) => !Object.hasOwn(oldPins, id)),
    released: Object.keys(oldPins).filter((id) => !Object.hasOwn(nextPins, id)),
    lost,
    redirected,
    added: [...remaining.values()].flatMap((edges) => edges.map((e) => e.line)),
    groups,
    otherLevels:
      groups.length > 0 || shared(before.edit) !== shared(after.edit),
  };
}
