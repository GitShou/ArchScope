import { sourceReports } from "./analysisSummary";
import { comparisonStatus } from "./awsComparison";
import type { Evidence } from "./awsConsole";
import type { Graph } from "./model";
import {
  findings,
  type Finding,
  targetKey,
  investigationSteps,
} from "./diagnostics";

export type Difference = "" | "新規" | "継続" | "解消" | "未確認" | "再発";
export type Entry = Finding & {
  change: Difference;
  past: boolean;
  key: string;
};
export const differences: Difference[] = [
  "新規",
  "継続",
  "解消",
  "再発",
  "未確認",
];

function recorded(g: Graph, rows: Finding[]) {
  return (
    !g.metadata?.partial &&
    g.metadata?.diagnostics_recorded !== false &&
    !rows.some(({ d }) =>
      ["DIAGNOSTIC_INVALID", "TF_DIAGNOSTICS_TRUNCATED"].includes(d.code),
    )
  );
}
// The plan may lack a stable design ID when its address could not be
// expanded. Compare physical IDs only in memory, never by array position.
function instanceSubject(node: string, item: Evidence) {
  const id = item.tf_instance_id ?? item.id;
  if (typeof id !== "string" || !id.trim()) return null;
  return JSON.stringify([
    node,
    item.tf_instance_id == null ? "physical" : "tf",
    id,
  ]);
}

type ComparisonBucket = Map<string | null, boolean>;
function recordSubject(
  bucket: ComparisonBucket,
  subject: string | null,
  confirmed: boolean,
) {
  // A damaged duplicate must not disappear when the row order changes.
  bucket.set(subject, confirmed && bucket.get(subject) !== false);
}

// A different resource of the same service is not evidence that the
// previous resource was successfully verified.
function comparisonScope(g: Graph) {
  const scopes = new Map<string, ComparisonBucket>();
  const targets =
    g.targets ??
    (g.inventory ? [{ ...g.inventory, comparison: g.comparison }] : []);
  for (const target of targets) {
    for (const row of target.comparison ?? []) {
      const key = JSON.stringify([targetKey(target), g.nodes[row.node]?.type]);
      if (!scopes.has(key)) scopes.set(key, new Map());
      const bucket = scopes.get(key)!;
      if (row.instances?.length) {
        for (const instance of row.instances)
          recordSubject(
            bucket,
            instanceSubject(row.node, instance),
            comparisonStatus(instance.status) !== "unknown",
          );
      } else {
        recordSubject(
          bucket,
          JSON.stringify([row.node]),
          comparisonStatus(row.status) !== "unknown",
        );
      }
    }
  }
  return scopes;
}

// Completion of a different investigation (or a plan that was only
// proposed to the model but not checked) cannot clear a previous failure.
function recheckedInvestigation(g: Graph, other: Graph) {
  const checked = new Set(investigationSteps(g, true));
  const previous = investigationSteps(other);
  return previous.length > 0 && previous.every((step) => checked.has(step));
}

function scope(g: Graph, other: Graph, rows: Finding[]) {
  const repos = new Set([
    ...(g.metadata?.repositories ?? []),
    ...Object.values(g.nodes).map((n) => n.repository),
    g.metadata?.scope?.repository,
    ...(g.metadata?.iac_coverage ?? []).map((i) => i.repository),
    ...sourceReports(g).map((r) => r.id),
  ]);
  const active = new Set(Object.keys(g.nodes));
  const aws = new Map(
    (
      g.targets ??
      (g.inventory ? [{ ...g.inventory, inventory: g.inventory }] : [])
    ).map((t) => [targetKey(t), t.inventory]),
  );
  const stacks = new Set(Object.values(g.nodes).map((n) => n.stack_id));
  const templates = new Set(g.metadata?.templates ?? []);
  const paths = new Set<string>();
  for (const n of Object.values(g.nodes)) {
    const file = n.source?.template;
    if (file)
      paths.add(
        JSON.stringify([
          n.repository || g.metadata?.scope?.repository || "",
          n.repository && file.startsWith(n.repository + "/")
            ? file.slice(n.repository.length + 1)
            : file,
        ]),
      );
  }
  const checked = recorded(g, rows);
  const attemptedAI =
    !!g.ai_usage?.api_attempts &&
    g.ai_usage.provider !== "mock" &&
    !g.diagnostics.some((d) =>
      [
        "AI_SETTINGS_INVALID",
        "BEDROCK_SKIPPED",
        "CODEX_SKIPPED",
        "OPENAI_SKIPPED",
        "INVESTIGATION_STOPPED",
      ].includes(d.code),
    );
  const aiNodes = new Set([
    ...(g.investigation?.plan ?? [])
      .filter((step) => step.status === "checked" || step.status === "proposed")
      .flatMap((step) => [step.from, step.to]),
    ...(g.inferred ?? []).flatMap((row) => [row.from, row.to]),
  ]);
  const unidentified = new Set(
    rows.filter((x) => !x.identified).map((x) => x.family),
  );
  const coverage = comparisonScope(g);
  const priorCoverage = comparisonScope(other);
  return (x: Finding) => {
    if (
      !checked ||
      unidentified.has(x.family) ||
      (x.repo && !repos.has(x.repo)) ||
      (x.node && !active.has(x.node))
    )
      return false;
    if (x.parameter) {
      const rootId = x.stack.split("/")[0];
      const root = g.cfn?.[rootId];
      const schema = x.stack === rootId ? root : root?.children?.[x.stack];
      return (
        !!schema?.fields &&
        Object.hasOwn(schema.fields, x.parameter) &&
        (!x.d.source?.template || schema.file === x.d.source.template)
      );
    }
    if (x.d.code.endsWith("PARAMETER_MISSING")) return false;
    if (x.d.code === "TF_VARS_SKIPPED") {
      const { scope: stack, file } = x.d;
      return !!(
        stack &&
        file &&
        g.metadata?.tf_vars_checked?.[stack]?.includes(file)
      );
    }
    if (["TF_MODULE_UNREACHABLE", "TF_DEPENDENCY_SKIPPED"].includes(x.d.code)) {
      const file = x.d.file || x.d.scope;
      const prefix = g.metadata?.repositories && x.repo ? x.repo + "/" : "";
      return !!file && templates.has(prefix + file);
    }
    if (x.area === "AWS 照合") {
      const inv = aws.get(x.target);
      if (x.missing?.length)
        return x.missing.every((key) => inv?.coverage?.[key] === "complete");
      if (!inv || (x.kind && inv.coverage?.[x.kind] !== "complete"))
        return false;
      if (!["AWS_MATCH_UNKNOWN", "AWS_COVERAGE_MISSING"].includes(x.d.code))
        return true;
      const key = JSON.stringify([x.target, x.kind]);
      const a = priorCoverage.get(key),
        b = coverage.get(key);
      // Only compare the affected subjects. A different unresolved object
      // of the same type does not invalidate a confirmed result for this one.
      if (!a || !b) return false;
      const unknown = [...a].filter(([, known]) => !known);
      return (
        unknown.length > 0 &&
        unknown.every(([id]) => id !== null && b.get(id) === true)
      );
    }
    if (x.area === "AI 推定") {
      // A fresh pass through one endpoint does not establish resolution
      // of the previous conflict between a specific set of proposals.
      if (x.d.code === "AI_CONFLICT")
        return (
          !!x.d.scope &&
          !!g.inferred?.some(
            (item) => item.conflict === x.d.scope && item.conflict_resolved,
          )
        );
      const provider =
        (
          {
            BEDROCK_SKIPPED: "bedrock",
            OPENAI_SKIPPED: "openai",
            CODEX_SKIPPED: "codex",
          } as Record<string, string>
        )[x.d.code] || other.ai_usage?.provider;
      if (!attemptedAI || !provider || provider !== g.ai_usage?.provider)
        return false;
      if (
        (x.d.code.startsWith("INVESTIGATION_") || other.investigation) &&
        g.investigation?.reason !== "complete"
      )
        return false;
      if (!!g.investigation !== !!other.investigation) return false;
      if (x.node && !aiNodes.has(x.node)) return false;
      if (x.d.code === "INVESTIGATION_STOPPED")
        return recheckedInvestigation(g, other);
      return !g.investigation || g.investigation.reason === "complete";
    }
    if (!x.identified) return false;
    if (x.area === "ソース解析")
      return sourceReports(g).some((r) => !x.repo || r.id === x.repo);
    if (x.d.code === "IAC_FILE_SKIPPED")
      return paths.has(JSON.stringify([x.repo, x.d.scope]));
    if (["IAC_SCAN_INCOMPLETE", "IAC_OMISSIONS_INCOMPLETE"].includes(x.d.code))
      return false;
    if (x.d.code === "ROOT_SKIPPED") return stacks.has(x.d.scope);
    if (
      x.d.code === "DIAGNOSTIC_INVALID" ||
      x.d.code === "TF_DIAGNOSTICS_TRUNCATED"
    )
      return false;
    return true;
  };
}

// Compare occurrences, not translated text or counts alone. A diagnostic that
// dropped out because the relevant scope was not checked remains unconfirmed.
export function compareFindings(
  items: Finding[],
  g: Graph,
  previous?: Graph,
  earlier?: Graph,
): Entry[] {
  const result: Entry[] = [];
  if (!previous)
    return items.map((row) => ({
      ...row,
      change: "",
      past: false,
      key: "now-" + row.index,
    }));
  const old = findings(previous);
  const older = new Set(
    earlier
      ? findings(earlier)
          .filter((x) => x.identified)
          .map((x) => x.identity)
      : [],
  );
  const counts = new Map<string, number>();
  for (const x of old)
    if (x.identified) counts.set(x.identity, (counts.get(x.identity) ?? 0) + 1);
  const now = scope(g, previous, items),
    then = scope(previous, g, old);
  for (const x of items) {
    const n = x.identified ? (counts.get(x.identity) ?? 0) : 0;
    const change = n
      ? "継続"
      : !then(x)
        ? "未確認"
        : older.has(x.identity)
          ? "再発"
          : "新規";
    if (n) counts.set(x.identity, n - 1);
    result.push({ ...x, change, past: false, key: "now-" + x.index });
  }
  for (const x of old) {
    const n = x.identified ? (counts.get(x.identity) ?? 0) : 1;
    if (!n) continue;
    counts.set(x.identity, n - 1);
    result.push({
      ...x,
      change: now(x) ? "解消" : "未確認",
      past: true,
      key: "past-" + x.index,
    });
  }
  return result;
}
export type FilterKey =
  | "severity"
  | "area"
  | "repo"
  | "stackName"
  | "service"
  | "target"
  | "action"
  | "change";
export type Filters = Record<FilterKey, string> & {
  query: string;
  group: string;
  sort: string;
};
export const initialFilters: Filters = {
  query: "",
  severity: "",
  area: "",
  repo: "",
  stackName: "",
  service: "",
  target: "",
  change: "",
  action: "",
  group: "",
  sort: "",
};
export const fields: Record<FilterKey, string> = {
  severity: "重要度",
  area: "分類",
  repo: "リポジトリ",
  stackName: "スタック",
  service: "サービス",
  target: "AWS 対象",
  action: "対処方法",
  change: "変化",
};
export const keys = Object.keys(fields) as FilterKey[];
export function filterFindings(rows: Entry[], f: Filters) {
  const q = f.query.toLowerCase().trim().split(/\s+/);
  const visible = rows.filter(
    (r) =>
      keys.every((k) => !f[k] || r[k] === f[k]) &&
      q.every((term) => r.search.includes(term)),
  );
  if (f.sort === "name")
    visible.sort((a, b) =>
      a.label.localeCompare(b.label, "ja", { numeric: true }),
    );
  if (f.sort === "count")
    visible.sort((a, b) => (b.d.count ?? 1) - (a.d.count ?? 1));
  if (f.sort === "severity" || !f.sort) {
    const ranks = { 重要: 0, 警告: 1, 情報: 2 };
    visible.sort((a, b) => ranks[a.severity] - ranks[b.severity]);
  }
  return visible;
}
export function groupKey(r: Entry, mode: string) {
  if (mode === "service") return r.service || "サービス未特定";
  if (mode === "stack") return r.stackName || "スタック未特定";
  if (mode === "cause") return [r.title, r.reason].filter(Boolean).join(" ・ ");
  return "";
}

export function diagnosticPage(
  groups: Map<string, Entry[]>,
  collapsed: Set<string>,
  max: number,
) {
  const page: {
    name: string;
    buttons: Entry[];
    total: number;
    hidden: boolean;
  }[] = [];
  let remaining = max;
  for (const [name, entries] of groups) {
    if (!remaining) return { page, hasMore: true };
    const hidden = collapsed.has(name);
    const buttons = hidden ? [] : entries.slice(0, remaining);
    page.push({ name, buttons, total: entries.length, hidden });
    if (!hidden && buttons.length < entries.length)
      return { page, hasMore: true };
    remaining -= hidden ? 1 : buttons.length;
  }
  return { page, hasMore: false };
}
