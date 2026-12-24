import type { Options } from "./settings";

export type Site = { file: string; line: number; kind?: string };
export type Proposal = {
  review_edge?: string;
  reference?: string;
  decision?: "approved" | "rejected" | "pending";
  from: string;
  to: string;
  operation: string;
  file: string;
  line: number;
  confidence?: "medium" | "low";
  evidence_sites?: Site[];
  conflict?: string;
  conflict_resolved?: boolean;
  model?: string;
  round?: number;
};
type Step = {
  id: string;
  action: string;
  from: string;
  to?: string;
  operation?: string;
  sites: Site[];
  status: "planned" | "checked" | "proposed" | "skipped" | "blocked";
  reason?: string;
};
type Issue = {
  id: string;
  node?: string;
  code: string;
  operation?: string;
  to?: string;
};
export type Plan = {
  plan?: Step[];
  unresolved?: Issue[];
  omitted?: number;
  rounds?: number;
  conflicts?: number;
};
export type Investigation = Plan & {
  reason: string;
  intent: string[];
  history: {
    round: number;
    node: string;
    action: string;
    result: Record<string, unknown>;
    model?: string;
    id?: string;
  }[];
};
export type ScheduledModel = {
  start_round: number;
  model: string;
  input_rate?: string;
  output_rate?: string;
};
export type ModelStats = {
  start_round: number;
  model: string;
  requests: number;
  api_attempts: number;
  input_tokens?: number;
  output_tokens?: number;
  estimated_usd?: string;
  usage_unknown?: boolean;
  reserved_usd?: string;
};

export function forTarget(data: Plan, target: string) {
  const plan = (data.plan ?? []).filter(
    (step) => !target || step.from === target || step.to === target,
  );
  const ids = new Set(plan.map((step) => step.id));
  const unresolved = (data.unresolved ?? []).filter(
    (row) =>
      !target || row.node === target || row.to === target || ids.has(row.id),
  );
  return { plan, unresolved, omitted: data.omitted ?? 0 };
}

// The AWS mapping selector deliberately excludes application code. The
// investigation can also focus on either endpoint of a planned action.
export function investigationTargets(
  nodes: Record<string, string>,
  data?: Plan,
) {
  const targets = new Map(Object.entries(nodes));
  function add(id: string | undefined, site?: Site) {
    if (id && !targets.has(id))
      targets.set(id, site ? site.file + ":" + site.line : id);
  }
  for (const row of data?.plan ?? []) {
    add(row.from, row.sites[0]);
    add(row.to, row.sites.at(-1));
  }
  return targets;
}

export function previewRequests<T extends { evidence_ids?: string[] }>(
  requests: T[],
  plan: Plan | undefined,
  target: string,
) {
  if (!target || !plan?.plan) return requests;
  const ids = new Set(forTarget(plan, target).plan.map((row) => row.id));
  return requests.filter(
    (row) => row.evidence_ids?.[0] && ids.has(row.evidence_ids[0]),
  );
}

export function previewExecution(
  o: Options,
  preview?: {
    preview_digest: string;
    investigation?: Plan;
    requests: { evidence_ids?: string[] }[];
  },
) {
  const requests = previewRequests(
    preview?.requests ?? [],
    preview?.investigation,
    o.investigation ? o.focus : "",
  );
  // An empty investigation still records unresolved issues. Only verify can
  // add actions after matching the AWS inventory to the design.
  const noActions = !!(
    o.ai &&
    o.investigation &&
    preview?.investigation &&
    !requests.length &&
    o.mode !== "verify"
  );
  const localOnly = !!(
    o.ai &&
    o.mode === "local" &&
    preview?.requests.length === 0 &&
    !noActions
  );
  const options = localOnly
    ? {
        ...o,
        ai: false,
        investigation: false,
        ...switchOff,
        focus: "",
        review_relations: false,
      }
    : { ...o, preview_digest: preview?.preview_digest };
  return { options, requests, noActions, localOnly };
}

const reasons: Record<string, string> = {
  complete: "完了",
  cancelled: "中断",
  limit: "ラウンド上限",
  rejected: "対象外または重複",
  error: "調査中のエラー",
  budget: "予算上限",
  no_targets: "調査対象なし",
  input_limit: "入力上限",
  api_limit: "AWS API の呼び出し上限",
  pending: "未調査",
  not_selected: "今回の調査では未選択",
  no_proposal: "確認した根拠からは判断できません",
  scope: "調査範囲外",
  source_changed: "根拠ファイルが変更されたため停止",
  conflict: "候補同士が競合",
  static_conflict: "静的解析の結果と競合",
  duplicate: "同じ調査を実施済み",
  unsupported: "未対応の調査",
  PARAMETER_MISSING: "パラメータ未指定",
  UNRESOLVED_CONDITION: "条件を判定できません",
  REFERENCE_UNRESOLVED: "参照先を特定できません",
  INVESTIGATION_SOURCE_LIMIT: "関連ファイル・候補探索の上限",
  APPLICATION_LIMIT: "アプリの経路数・処理数の上限",
  APPLICATION_INCOMPLETE: "アプリ解析の上限またはファイルの解析失敗",
  TF_EXPRESSION_UNRESOLVED: "Terraform の式を解決できません",
  WORKFLOW_TARGET_UNRESOLVED: "ワークフローの実行先を特定できません",
  UNSUPPORTED_INTRINSIC: "未対応の組み込み関数",
  UNSUPPORTED_RESOURCE_TYPE: "未対応のリソース種別",
};
export function investigationReason(code: string) {
  return Object.hasOwn(reasons, code) ? reasons[code] : code;
}

export function approvalNotice(
  rows: Proposal[],
  index: number,
  next: string,
  label: (id: string) => string,
) {
  const row = rows[index];
  if (!row.conflict || next !== "approved") return;
  const others = rows.filter(
    (op, i) =>
      i !== index && op.conflict === row.conflict && op.decision !== "rejected",
  );
  return (
    label(row.from) +
    " → " +
    label(row.to) +
    "（" +
    row.operation +
    "）を承認しますか？\n" +
    (others.length
      ? "競合する他の候補 " + others.length + " 件は却下されます。\n"
      : "") +
    "承認後も推定として表示します。"
  );
}

export const switchOff = {
  switch_round: 0,
  switch_model: "",
  switch_input_rate: "",
  switch_output_rate: "",
};
export function switchOptions(current: Options, patch: Partial<Options>) {
  const o = { ...current, ...patch };
  if (
    !o.ai ||
    !o.investigation ||
    !o.switch_round ||
    o.provider !== current.provider ||
    o.switch_round > o.rounds
  )
    return switchOff;
  const paid =
    (o.provider === "bedrock" || o.provider === "openai") &&
    o.switch_model === current.switch_model;
  return {
    switch_round: o.switch_round,
    switch_model: o.switch_model,
    switch_input_rate: paid ? o.switch_input_rate : "",
    switch_output_rate: paid ? o.switch_output_rate : "",
  };
}
