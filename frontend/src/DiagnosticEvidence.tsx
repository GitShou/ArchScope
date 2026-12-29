import { useMemo } from "react";
import type { Entry } from "./diagnosticHistory";
import type { Graph } from "./model";

// A neighbouring line is not by itself evidence that the finding affects it.
function evidence(g: Graph, { node, d }: Entry) {
  const named = (id: string) => {
    const n = g.nodes[id];
    if (!n?.logical_id) return "";
    return [n.repository, n.annotation?.label || n.logical_id]
      .filter(Boolean)
      .join(" / ");
  };
  const references = new Set(d.ref_ids);
  if (d.entity_id && d.code.endsWith("PARAMETER_MISSING"))
    for (const [id, ref] of Object.entries(g.references ?? {}))
      if (ref?.direct_target_id === d.entity_id) references.add(id);
  const sources = new Set<string>();
  const names = new Set<string>();
  const candidates = new Set<string>();
  for (const id of references) {
    const ref = g.references?.[id];
    if (!ref || ref.status === "inactive") continue;
    if (named(ref.source_entity) && ref.source_entity !== node)
      sources.add(ref.source_entity);
    // Only static logical names. Do not print arbitrary import names,
    // expressions, property values or paths from a reference record.
    if (
      ref.direct_target &&
      ["REF", "GET_ATT", "SUB", "DEPENDS_ON", "CONDITION"].includes(
        ref.kind ?? "",
      ) &&
      /^[A-Za-z][A-Za-z0-9]{0,254}$/.test(ref.direct_target)
    )
      names.add(ref.direct_target);
    if (ref.direct_target_id && named(ref.direct_target_id))
      candidates.add(ref.direct_target_id);
    if (Array.isArray(ref.resolved_target_ids))
      for (const target of ref.resolved_target_ids)
        if (named(target)) candidates.add(target);
  }
  const lines: string[] = [];
  let total = 0,
    conditional = 0;
  if (node || references.size) {
    for (const e of g.edges) {
      if (e.status === "inactive") continue;
      if (node && (e.source_id === node || e.target_id === node)) {
        total++;
        if (e.status === "conditional") conditional++;
      }
      const linked =
        references.size > 0 &&
        ((e.reference && references.has(e.reference)) ||
          (Array.isArray(e.evidence_ids) &&
            e.evidence_ids.some((id) => {
              const ids = g.evidence?.[id]?.reference_ids;
              return (
                Array.isArray(ids) && ids.some((key) => references.has(key))
              );
            })));
      if (linked) {
        const a = named(e.source_id),
          b = named(e.target_id);
        if (a && b)
          lines.push(
            (e.status === "conditional" ? "条件付き " : "") +
              (e.kind === "CONTAINS" ? "配置・所属 " : "") +
              a +
              " → " +
              b,
          );
      }
    }
  }
  if (d.code === "AI_CONFLICT" && d.scope)
    for (const row of g.inferred ?? [])
      if (
        row.conflict === d.scope &&
        row.decision !== "rejected" &&
        named(row.to)
      )
        candidates.add(row.to);
  return { names, sources, candidates, lines, total, conditional, named };
}

export function DiagnosticEvidence({
  graph,
  item,
  locate,
}: {
  graph: Graph;
  item: Entry;
  locate: (id: string) => void;
}) {
  const { names, sources, candidates, lines, total, conditional, named } =
    useMemo(() => evidence(graph, item), [graph, item]);
  const cards = (label: string, ids: Set<string>) =>
    ids.size > 0 && (
      <>
        <dt>{label}</dt>
        <dd>
          {[...ids].slice(0, 12).map((id) =>
            item.past ? (
              <div key={id}>{named(id)}</div>
            ) : (
              <button
                key={id}
                title={graph.nodes[id]?.source?.template}
                onClick={() => locate(id)}
              >
                {named(id)}
              </button>
            ),
          )}
          {ids.size > 12 && <small>ほか {ids.size - 12} 件</small>}
        </dd>
      </>
    );
  return (
    <>
      {names.size > 0 && (
        <>
          <dt>参照先の指定</dt>
          <dd>{[...names].join("、")}</dd>
        </>
      )}
      {cards("参照元", sources)}
      {cards("接続先候補", candidates)}
      {item.node && (
        <>
          <dt>静的な接続</dt>
          <dd>
            {total} 本
            {conditional > 0 && "（うち条件付き " + conditional + " 本）"}
          </dd>
        </>
      )}
      {(item.node || sources.size > 0 || !!item.d.ref_ids?.length) && (
        <>
          <dt>指摘に関連する線</dt>
          <dd>
            {lines.length === 0
              ? "特定できません"
              : lines.slice(0, 12).map((line, i) => <div key={i}>{line}</div>)}
            {lines.length > 12 && <small>ほか {lines.length - 12} 本</small>}
          </dd>
        </>
      )}
    </>
  );
}
