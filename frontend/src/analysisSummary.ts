import type { Graph } from "./model";

export function analysisSummary(graph: Graph) {
  const rows = graph.inferred ?? [];
  const usage = graph.ai_usage;
  const stopped = graph.diagnostics.some((d) =>
    [
      "AI_SETTINGS_INVALID",
      "CODEX_SKIPPED",
      "BEDROCK_SKIPPED",
      "OPENAI_SKIPPED",
    ].includes(d.code),
  );
  const approved = rows.filter((r) => r.decision === "approved").length;
  const rejected = rows.filter((r) => r.decision === "rejected").length;
  const pending = rows.length - approved - rejected;
  const state = stopped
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
    diagnostics: graph.diagnostics.length,
    comparison: graph.comparison?.length,
    unknown: graph.comparison?.filter((d) => d.status === "unknown").length,
    changed: graph.comparison?.filter((d) => d.status === "changed").length,
  };
}
