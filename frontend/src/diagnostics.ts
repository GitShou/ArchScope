import { rawIssues, sourceIssues } from "./analysisSummary";
import type { Diagnostic, Graph } from "./model";
import { explain, importance } from "./diagnosticCatalog";
import { graphStacks } from "./stackLabels";
import { serviceOf } from "./resourceFilter";

export function areaOf(code: string) {
  if (code.startsWith("AWS_") || code === "INCOMPLETE") return "AWS 照合";
  if (/^(?:AI_|BEDROCK_|OPENAI_|CODEX_|INVESTIGATION_|REVIEW_)/.test(code))
    return "AI 推定";
  if (/^(?:SOURCE_|APPLICATION_|ENDPOINT_|PHP_|PIPELINE_)/.test(code))
    return "ソース解析";
  if (/^(?:TF_|TERRAFORM_)/.test(code)) return "Terraform";
  if (/^(?:DIAGNOSTIC_|REPOSITORY_|IAC_|ROOT_)/.test(code)) return "入力・記録";
  return "構成・参照";
}
export function targetKey(t: { account: string; region: string }) {
  return t.account + "/" + t.region;
}
// Older runs sometimes recorded only a count or an exception name.
// Never infer persistence or recurrence for those anonymous groups.
function identified(d: Diagnostic, plan: string[]) {
  switch (d.code) {
    case "TF_VARS_SKIPPED":
      return !!(d.scope && d.file);
    case "AI_CONFLICT":
      return !!d.scope;
    case "INVESTIGATION_STOPPED":
      return !!plan.length;
    case "AWS_MATCH_UNKNOWN":
    case "AWS_COVERAGE_MISSING":
    case "SOURCE_UNSUPPORTED":
    case "UNRESOLVED_REFERENCE":
    case "REFERENCE_UNRESOLVED":
    case "AMBIGUOUS_REFERENCE":
      return !!d.issue_key;
    case "DIAGNOSTIC_INVALID":
    case "TF_DIAGNOSTICS_TRUNCATED":
      return false;
    default:
      return true;
  }
}

export function investigationSteps(graph: Graph, checked = false) {
  return (graph.investigation?.plan ?? [])
    .filter(
      (s) => !checked || s.status === "checked" || s.status === "proposed",
    )
    .map((s) => JSON.stringify([s.action, s.from, s.to, s.operation, s.sites]))
    .sort();
}

// A collection failure may concern a stack or a relation lookup even when
// the type itself was fully collected. Compare these keys only in memory;
// never add stack names or target ARNs to the diagnostic or its search text.
function failedLookups(graph: Graph) {
  const groups = new Map<string, string[]>();
  const inventories = graph.targets?.map((t) => t.inventory) ?? [
    graph.inventory,
  ];
  for (const inventory of inventories) {
    if (!inventory) continue;
    for (const [key, state] of Object.entries(inventory.coverage ?? {})) {
      if (state === "complete") continue;
      const kind = key.startsWith("stack:")
        ? "AWS::CloudFormation::Stack"
        : key.startsWith("targets:")
          ? "AWS::ElasticLoadBalancingV2::TargetGroup"
          : key.replace(/^relations:/, "");
      const group = JSON.stringify([targetKey(inventory), kind]);
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group)!.push(key);
    }
  }
  for (const keys of groups.values()) keys.sort();
  return groups;
}

export type Finding = ReturnType<typeof findings>[number];
export function findings(g: Graph, offline = false) {
  const { labels } = graphStacks(g);
  const list = offline ? g.diagnostics : rawIssues(g);
  const targets = (g.targets ?? (g.inventory ? [g.inventory] : [])).map(
    targetKey,
  );
  const plan = offline ? [] : investigationSteps(g);
  const failures = offline ? undefined : failedLookups(g);
  return list
    .map((d, index) => {
      const area = areaOf(d.code);
      const key = d.entity_id || d.scope || "";
      const node =
        key && Object.hasOwn(g.nodes, key) ? g.nodes[key] : undefined;
      const repo =
        d.repository ||
        node?.repository ||
        (d.code.startsWith("REPOSITORY_") ? d.scope : "") ||
        (!["AWS 照合", "AI 推定"].includes(area)
          ? g.metadata?.scope?.repository
          : "") ||
        "";
      const [owner, parameter] = d.entity_id ? key.split("@parameter/") : [key];
      const stack = node?.stack_id || owner.split("#")[0];
      const stackName = labels.get(stack) || "";
      const target =
        d.target ||
        (area === "AWS 照合"
          ? targets.find((t) => d.scope?.startsWith(t)) ||
            (targets.length === 1 ? targets[0] : "")
          : "");
      const kind = d.kind || node?.type || "";
      const service = kind ? serviceOf(kind) : "";
      const missing =
        d.code === "INCOMPLETE"
          ? failures?.get(JSON.stringify([target, kind]))
          : undefined;
      const file =
        d.file ||
        d.source?.template ||
        node?.source?.template ||
        (/^(?:IAC_FILE|IAC_SCAN|PIPELINE_|ENDPOINT_|PHP_|TF_DEPENDENCY_)/.test(
          d.code,
        )
          ? d.scope
          : "") ||
        "";
      const line = d.source?.line || node?.source?.line;
      const location = file + (line ? " ・ " + line + " 行目" : "");
      const label =
        node?.annotation?.label ||
        node?.logical_id ||
        (parameter ? "パラメータ " + parameter : "") ||
        d.kind ||
        file ||
        stackName ||
        target ||
        repo ||
        (area === "AI 推定"
          ? "AI 解析"
          : d.scope?.includes("__")
            ? "対象名の記録なし"
            : d.scope) ||
        "解析全体";
      const caption =
        stackName || [repo, target, kind].filter(Boolean).join(" / ");
      const description = explain(d);
      const issues =
        !offline && area === "ソース解析" ? sourceIssues(g, d) : [];
      // Internal keys stay separate from captions and line numbers. Reformatting a
      // template or renaming a display label must not resolve an outstanding issue.
      const identity = JSON.stringify([
        d.code,
        d.reason,
        repo,
        key,
        d.scope,
        d.issue_key,
        missing,
        d.code === "INVESTIGATION_STOPPED"
          ? [g.ai_usage?.provider, plan]
          : null,
        target,
        d.kind,
        file,
        d.path,
      ]);
      const search = [
        label,
        caption,
        location,
        ...issues.map((issue) => issue.file),
        kind,
        node?.logical_id,
        service,
        repo,
        description.title,
        description.reason,
        d.code,
        d.reason,
        d.path,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return {
        d,
        index,
        area,
        identity,
        missing,
        identified: identified(d, plan),
        family: JSON.stringify([d.code, repo, target, kind]),
        repo,
        sourceIssues: issues,
        node: node?.id,
        stackName,
        stack,
        parameter,
        target,
        service,
        kind,
        location,
        label,
        caption,
        search,
        ...description,
      };
    })
    .sort(
      (a, b) =>
        importance.indexOf(a.severity) - importance.indexOf(b.severity) ||
        a.index - b.index,
    );
}
