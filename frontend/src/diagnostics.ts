import { rawIssues } from "./analysisSummary";
import type { Graph } from "./model";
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
export type Finding = ReturnType<typeof findings>[number];
export function findings(g: Graph, offline = false) {
  const { labels } = graphStacks(g);
  const list = offline ? g.diagnostics : rawIssues(g);
  const targets = (g.targets ?? (g.inventory ? [g.inventory] : [])).map(
    targetKey,
  );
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
      const stack = node?.stack_id || key.split("#")[0];
      const stackName = labels.get(stack) || "";
      const target =
        d.target ||
        (area === "AWS 照合"
          ? targets.find((t) => d.scope?.startsWith(t)) ||
            (targets.length === 1 ? targets[0] : "")
          : "");
      const kind = d.kind || node?.type || "";
      const service = kind ? serviceOf(kind) : "";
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
      // Internal keys stay separate from captions and line numbers. Reformatting a
      // template or renaming a display label must not resolve an outstanding issue.
      const identity = JSON.stringify([
        d.code,
        d.reason,
        repo,
        key,
        target,
        d.kind,
        file,
        d.path,
      ]);
      const search = [
        label,
        caption,
        location,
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
        repo,
        node: node?.id,
        stackName,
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
