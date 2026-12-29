import type { Graph, Diagnostic } from "./model";
import { comparisonStatus } from "./awsComparison";

// Count each design resource once, also when a Terraform plan expands it.
// A resource may have both changed and unverified instances.
export function comparisonCounts(rows: Graph["comparison"]) {
  let changed = 0,
    unknown = 0,
    instances = 0,
    instanceChanges = 0,
    instanceUnknown = 0;
  for (const row of rows ?? []) {
    const group = row.instances;
    if (group?.length) {
      instances += group.length;
      const priorChanges = instanceChanges;
      const priorUnknown = instanceUnknown;
      for (const item of group) {
        const status = comparisonStatus(item.status);
        if (status === "changed") instanceChanges++;
        if (status === "unknown") instanceUnknown++;
      }
      if (priorChanges !== instanceChanges) changed++;
      if (priorUnknown !== instanceUnknown) unknown++;
    } else {
      const status = comparisonStatus(row.status);
      if (status === "changed") changed++;
      if (status === "unknown") unknown++;
    }
  }
  return {
    comparison: rows?.length,
    changed,
    unknown,
    instances,
    instanceChanges,
    instanceUnknown,
  };
}

const outcomes: Record<string, string> = {
  no_targets: "調査対象なし",
  limit: "調査回数の上限",
  input_limit: "入力上限で中断",
  api_limit: "AWS API の呼び出し上限で中断",
  cancelled: "調査を中止",
  source_changed: "根拠が変わったため中断",
  budget: "予算上限で中断",
  error: "調査中にエラー",
  rejected: "対象外または重複",
  complete: "調査完了",
};

export function sourceReports(g: Graph) {
  const repos = g.application?.repositories;
  return Array.isArray(repos)
    ? repos.filter(
        (r) =>
          r &&
          typeof r.id === "string" &&
          Array.isArray(r.languages) &&
          r.languages.every((l) => l && typeof l.total === "number") &&
          Array.isArray(r.issues),
      )
    : [];
}
export function sourceIssues(g: Graph, d: Diagnostic) {
  const id =
    d.repository ||
    (d.code === "APPLICATION_INCOMPLETE"
      ? d.scope
      : g.metadata?.scope?.repository);
  const issues = sourceReports(g).find((r) => r.id === id)?.issues ?? [];
  return issues.filter((item) => {
    if (typeof item?.reason !== "string" || typeof item.file !== "string")
      return false;
    const unsupported =
      item.category === "unsupported" || item.reason === "未対応の言語・拡張子";
    if (d.code === "SOURCE_UNSUPPORTED") return unsupported;
    if (d.code === "APPLICATION_INCOMPLETE")
      return (
        !unsupported &&
        (item.category === "failed" ||
          item.category === "other" ||
          /上限|失敗|不完全/.test(item.reason))
      );
    return item.file === (d.file || d.scope);
  });
}
export function rawIssues(g: Graph) {
  const rows: Diagnostic[] = [...g.diagnostics];
  const refKey = (
    entity?: string,
    path?: string,
    source?: Diagnostic["source"],
  ) => JSON.stringify([entity, path, source?.line, source?.column]);
  const existing = new Set(
    rows
      .filter((d) =>
        /REFERENCE|IMPORT_|PARAMETER_MISSING|UNRESOLVED_CONDITION/.test(d.code),
      )
      .map((d) => refKey(d.entity_id || d.scope, d.path, d.source)),
  );
  const linked = new Set(rows.flatMap((d) => d.ref_ids ?? []));
  for (const [id, ref] of Object.entries(g.references ?? {})) {
    if (linked.has(id)) continue;
    if (
      !ref ||
      typeof ref.source_entity !== "string" ||
      typeof ref.path !== "string"
    ) {
      rows.push({ code: "DIAGNOSTIC_INVALID", severity: "warning" });
      continue;
    }
    if (!["unknown", "unresolved", "ambiguous"].includes(ref.status)) continue;
    if (existing.has(refKey(ref.source_entity, ref.path, ref.source))) continue;
    rows.push({
      code: "REFERENCE_UNRESOLVED",
      entity_id: ref.source_entity,
      reason: ref.status,
      path: ref.path,
      source: ref.source,
    });
  }
  const reports = sourceReports(g);
  if (
    g.application?.repositories &&
    reports.length !== g.application.repositories.length
  )
    rows.push({ code: "DIAGNOSTIC_INVALID", severity: "warning" });
  for (const repo of reports) {
    const count = repo.languages.reduce((n, r) => n + r.unsupported, 0);
    if (count)
      rows.push({
        repository: repo.id,
        code: "SOURCE_UNSUPPORTED",
        count,
        ...(repo.unsupported_key ? { issue_key: repo.unsupported_key } : {}),
      });
  }
  const conflicts = new Set<string>();
  for (const item of g.inferred ?? []) {
    if (
      !item.conflict ||
      item.conflict_resolved ||
      conflicts.has(item.conflict)
    )
      continue;
    conflicts.add(item.conflict);
    rows.push({
      code: "AI_CONFLICT",
      entity_id: item.from,
      scope: item.conflict,
    });
  }
  return rows;
}

export function analysisSummary(graph: Graph) {
  const rows = graph.inferred ?? [];
  const usage = graph.ai_usage;
  const stopped = graph.diagnostics.some((d) =>
    [
      "INVESTIGATION_STOPPED",
      "AI_SETTINGS_INVALID",
      "CODEX_SKIPPED",
      "BEDROCK_SKIPPED",
      "OPENAI_SKIPPED",
    ].includes(d.code),
  );
  const approved = rows.filter((r) => r.decision === "approved").length;
  const rejected = rows.filter((r) => r.decision === "rejected").length;
  const pending = rows.length - approved - rejected;
  const reason = graph.investigation?.reason;
  const state =
    reason && Object.hasOwn(outcomes, reason)
      ? outcomes[reason]
      : stopped
        ? "中断・設定を確認"
        : usage?.provider === "mock"
          ? "模擬実行"
          : usage?.cache_hit
            ? "前回の推定を再利用"
            : usage?.api_attempts
              ? "実行記録あり"
              : graph.investigation
                ? "調査履歴あり"
                : rows.length
                  ? "判定候補あり"
                  : usage
                    ? "外部呼び出しなし"
                    : "実行記録なし";
  return {
    approved,
    rejected,
    pending,
    state,
    conflicts: new Set(
      rows
        .filter(
          (r) =>
            r.conflict && !r.conflict_resolved && r.decision !== "rejected",
        )
        .map((r) => r.conflict),
    ).size,
    resources: Object.keys(graph.nodes).length,
    relations: graph.edges.filter((e) => e.status !== "inactive").length,
    operations: graph.code_operations.length,
    unresolved: graph.investigation?.unresolved?.length,
    diagnostics: rawIssues(graph).length,
    ...comparisonCounts(graph.comparison),
  };
}
