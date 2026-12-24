import type { Graph, Link } from "./model";
import type { Resource } from "./resourceFilter";
export type Pos = { x: number; y: number };
export type Edit = {
  pins: Record<string, Pos>;
  levels?: Record<string, Record<string, Pos>>;
  hidden: string[];
  muted: string[];
  added: Link[];
  external?: Record<string, string>;
  groups?: { id: string; name: string; members: string[]; closed: boolean }[];
};
export const clear: Edit = {
  levels: {},
  pins: {},
  hidden: [],
  muted: [],
  added: [],
  external: {},
  groups: [],
};

export type EditHistory = { steps: Edit[]; index: number };

export function recordEdit(
  history: EditHistory,
  change: Partial<Edit>,
): EditHistory {
  const next = { ...history.steps[history.index], ...change };
  const steps = [...history.steps.slice(0, history.index + 1), next].slice(-51);
  return { steps, index: steps.length - 1 };
}
export function stepEdit(history: EditHistory, delta: number) {
  const index = history.index + delta;
  return history.steps[index] ? { ...history, index } : history;
}

// Keep the first card as the traversal root in the impact diagram.
export function selectCards(ids: string[], id: string, extend: boolean) {
  if (!extend) return [id];
  return ids.includes(id) ? ids.filter((key) => key !== id) : [...ids, id];
}

export function hideCards(data: Edit, ids: string[]) {
  return [...new Set([...data.hidden, ...ids])];
}

export function groupCards(
  data: Edit,
  ids: string[],
  name: string,
  id: string,
) {
  const groups = data.groups ?? [];
  const selected = new Set(ids);
  if (
    !name ||
    selected.size < 2 ||
    ids.some((key) => key.startsWith("group-")) ||
    groups.some(
      (g) => g.name === name || g.members.some((key) => selected.has(key)),
    )
  )
    return;
  return [...groups, { name, id, members: [...selected], closed: false }];
}

export const legacyKey = (x: Link) => JSON.stringify([x.a, x.b, x.label]);

// Keep the original identity when a group replaces either endpoint on screen.
export function linkKey(x: Link) {
  return (
    x.editKey ??
    JSON.stringify([
      x.a,
      x.b,
      x.label,
      x.kind,
      !!x.conditional,
      !!x.inferred,
      x.sourceLocation ?? x.src,
      x.evidence,
    ])
  );
}

export function muteKeys(line: Link) {
  return line.parts ? [...new Set(line.parts.map(linkKey))] : [linkKey(line)];
}

export function isMuted(muted: Set<string>, line: Link) {
  return muted.has(linkKey(line)) || muted.has(legacyKey(line));
}

export function applyEdits(
  g: Graph,
  lines: Link[],
  data: Edit,
  allowsService?: (n: Resource) => boolean,
) {
  if (
    !data.hidden.length &&
    !data.muted.length &&
    !data.added.length &&
    !data.groups?.length &&
    !Object.keys(data.external ?? {}).length
  ) {
    return {
      nodes: g.nodes,
      lines: lines.filter((x) => x.a !== x.b && g.nodes[x.a] && g.nodes[x.b]),
    };
  }
  const hidden = new Set(data.hidden);
  const muted = new Set(data.muted);
  const nodes: Record<string, Resource> = Object.fromEntries(
    Object.entries(g.nodes).filter(([id]) => !hidden.has(id)),
  );
  for (const [id, name] of Object.entries(data.external || {})) {
    if (!hidden.has(id))
      nodes[id] = {
        id,
        logical_id: name,
        type: "External::Manual::System",
        source: { template: "手動追加" },
      };
  }
  const mapped = new Map<string, string>();
  for (const group of data.groups || []) {
    const members = group.members.filter((id) => nodes[id]);
    if (group.closed && members.length) {
      const groupedTypes: string[] = [];
      for (const id of members) {
        const node = nodes[id];
        // Only a visible member may contribute a connection to the group.
        if (node && (!allowsService || allowsService(node))) {
          groupedTypes.push(node.type);
          mapped.set(id, group.id);
        }
        delete nodes[id];
      }
      if (groupedTypes.length && !hidden.has(group.id))
        nodes[group.id] = {
          id: group.id,
          logical_id: group.name + " (" + groupedTypes.length + ")",
          groupedTypes,
          type: "Manual::Group::Group",
          source: { template: "手動グループ" },
        };
    } else
      for (const id of members)
        nodes[id] = { ...nodes[id], manualGroup: group.name };
  }

  const result: Link[] = [];
  for (const x of data.added.length ? [...lines, ...data.added] : lines) {
    if (muted.size && isMuted(muted, x)) continue;
    const a = mapped.get(x.a) ?? x.a;
    const b = mapped.get(x.b) ?? x.b;
    if (a === b || !nodes[a] || !nodes[b]) continue;
    if (a === x.a && b === x.b) result.push(x);
    else {
      const folded = { ...x, a, b, editKey: linkKey(x) };
      if (!muted.size || !muted.has(legacyKey(folded))) result.push(folded);
    }
  }
  return { nodes, lines: result };
}
