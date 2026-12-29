export type Language = {
  language: string;
  total: number;
  analyzed: number;
  unsupported: number;
  excluded: number;
  failed: number;
};

export type SourceRepo = {
  id: string;
  technologies: string[];
  languages: Language[];
  issues: {
    file: string;
    reason: string;
    category?: "unsupported" | "failed" | "excluded" | "other";
  }[];
  issue_counts?: Record<string, number>;
  unsupported_key?: string;
  no_connections: number;
};

export const flowStatuses = {
  matched: "仕様・実装一致",
  implementation_only: "実装のみ",
  spec_only: "仕様のみ",
  unmatched: "一致なし",
  ambiguous: "候補複数",
  unresolved: "未解決",
  operation: "単独の操作",
};
export const stepStatuses = {
  static: "静的",
  conditional: "条件付き",
  inferred: "AI 推定",
  unresolved: "未解決",
};

const stages: Record<string, string> = {
  page: "画面",
  component: "コンポーネント",
  hook: "フック",
  http: "HTTP 呼び出し",
  proxy: "プロキシ",
  route: "ルーター",
  spec: "API 仕様",
  handler: "ハンドラー",
  function: "処理",
  database: "DB・キャッシュ",
  sdk: "AWS SDK",
  container: "コンテナ",
  infrastructure: "インフラ",
};
export function stageName(kind: string) {
  return Object.hasOwn(stages, kind) ? stages[kind] : kind;
}

export type SourceStep = {
  kind: string;
  label: string;
  repository: string;
  file: string;
  line: number;
  status: keyof typeof stepStatuses;
  node?: string;
  branch?: string;
  caller?: number;
  candidates?: string[];
  reason?: string;
};
export type ApiFlow = {
  id: string;
  method: string;
  path: string;
  status: keyof typeof flowStatuses;
  steps: SourceStep[];
  reason?: string;
};

export type Application = {
  version: 1;
  repositories: SourceRepo[];
  technologies: string[];
  flows: ApiFlow[];
  changes?: {
    previous: number;
    added: string[];
    removed: string[];
    unchanged: number;
    partial?: boolean;
  };
};

export function sourceTotals(rows: Language[]) {
  const totals = {
    total: 0,
    analyzed: 0,
    unsupported: 0,
    failed: 0,
    excluded: 0,
  };
  for (const row of rows) {
    totals.total += row.total;
    totals.analyzed += row.analyzed;
    totals.unsupported += row.unsupported;
    totals.failed += row.failed;
    totals.excluded += row.excluded;
  }
  return totals;
}

export function coverage(row: Omit<Language, "language">) {
  const supported = row.analyzed + row.failed;
  const eligible = row.total - row.excluded;
  const rate =
    eligible > 0
      ? Math.round((1000 * supported) / eligible) / 10 + "%"
      : "対象なし";
  return { supported, eligible, rate };
}

export function flowTitle(flow: ApiFlow) {
  return (
    [flow.method, flow.path].filter(Boolean).join(" ") ||
    flow.steps[0]?.label ||
    "呼び出し元不明"
  );
}

export function sourceLocation(step: SourceStep) {
  return (step.file || "定義元不明") + (step.line > 0 ? ":" + step.line : "");
}

export function filterFlows(
  flows: ApiFlow[],
  query: string,
  status: string,
  node = "",
) {
  const q = query.trim().toLowerCase();
  const match = (s: string) => s.toLowerCase().includes(q);
  return flows.filter(
    (flow) =>
      (!node || flow.steps.some((s) => s.node === node)) &&
      (!status || flow.status === status) &&
      (!q ||
        match(flowTitle(flow)) ||
        flow.steps.some(
          (s) => match(s.file) || match(s.repository) || match(s.label),
        )),
  );
}

export type Call = {
  step: SourceStep;
  actor: number;
  from?: number;
  target?: SourceStep;
};

// API definitions and deployment evidence are not runtime calls. A second
// database or SDK operation does not originate at the previous data store.
export function sequence(steps: SourceStep[]) {
  const actors: { name: string; repository: string }[] = [];
  const lanes = new Map<string, number>();
  const positions = new Map<number, number>();
  const evidence: SourceStep[] = [];
  const calls: Call[] = [];
  let parent: number | undefined;
  let branchPoint: number | undefined;
  let branch: string | undefined;
  steps.forEach((step, i) => {
    if (["spec", "infrastructure", "container"].includes(step.kind)) {
      evidence.push(step);
      // The target following an operation is evidence, not another runtime call.
      const previous = calls.at(-1);
      if (
        step.kind === "infrastructure" &&
        previous &&
        previous.step === steps[i - 1] &&
        ["sdk", "database"].includes(previous.step.kind)
      )
        previous.target = step;
      return;
    }
    const name = stageName(step.kind);
    const key = JSON.stringify([step.repository, name]);
    if (!lanes.has(key)) {
      lanes.set(key, actors.length);
      actors.push({ name, repository: step.repository });
    }
    if (branch !== step.branch) {
      if (branch) parent = branchPoint;
      else branchPoint = parent;
      branch = step.branch;
    }
    const from =
      step.caller === undefined ? parent : positions.get(step.caller);
    const index = calls.length;
    positions.set(i, index);
    calls.push({ step, actor: lanes.get(key)!, from });
    if (!["database", "sdk"].includes(step.kind)) parent = index;
  });
  return { actors, calls, evidence };
}
