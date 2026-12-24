import type { Graph, Link } from "./model";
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

export function applyEdits(g: Graph, lines: Link[], data: Edit) {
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
  const nodes = Object.fromEntries(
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
      for (const id of members) {
        mapped.set(id, group.id);
        delete nodes[id];
      }
      if (!hidden.has(group.id))
        nodes[group.id] = {
          id: group.id,
          logical_id: group.name + " (" + members.length + ")",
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
