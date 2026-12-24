import { useState } from "react";
import {
  forTarget,
  investigationReason,
  approvalNotice,
} from "./investigation";
import type {
  Plan,
  Investigation,
  ModelStats,
  Proposal,
  Site,
  ScheduledModel,
} from "./investigation";
import { usageText } from "./usage";

type Label = (id: string) => string;
const states = {
  planned: "予定",
  checked: "確認済み",
  proposed: "推定あり",
  skipped: "未実施",
  blocked: "調査不可",
};
const topics: Record<string, string> = {
  network: "通信・経路",
  storage: "データ保存",
  code: "コード",
  monitoring: "監視",
  queue: "非同期送信",
  summary: "要約",
  relationships: "リソース間の関係",
};
export function intentText(intent: string[]) {
  return intent
    .map((k) => (Object.hasOwn(topics, k) ? topics[k] : k))
    .join("・");
}
export function actionText(action: string) {
  return action === "inspect_source"
    ? "コードの確認"
    : action.startsWith("describe_")
      ? "AWS 照会 " + action
      : action;
}

const siteKinds: Record<string, string> = {
  page: "画面",
  component: "コンポーネント",
  hook: "フック",
  http: "HTTP 呼び出し",
  proxy: "プロキシ",
  route: "ルーター",
  container: "コンテナ",
  spec: "API 仕様",
  handler: "ハンドラー",
  function: "関数",
  class: "クラス",
  method: "メソッド",
  import: "読み込み",
  call: "呼び出し",
  sdk: "SDK 操作",
  binding: "設定",
  source: "参照元",
  target: "参照先",
  via: "経由",
};
function Sites({ sites }: { sites: Site[] }) {
  if (!sites.length) return null;
  return (
    <ul className="evidence-sites">
      {sites.map(({ file, line, kind }, i) => (
        <li key={i}>
          {file}:{line}
          {kind && Object.hasOwn(siteKinds, kind) && (
            <span> ・ {siteKinds[kind]}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

export function InvestigationPlan({
  data,
  target = "",
  label,
  preview = false,
}: {
  data: Plan;
  target?: string;
  label: Label;
  preview?: boolean;
}) {
  const [query, search] = useState("");
  const { plan, unresolved, omitted } = forTarget(data, target);
  const lookup = query.trim().toLowerCase();
  const matches = (...values: (string | undefined)[]) =>
    !lookup || values.some((value) => value?.toLowerCase().includes(lookup));
  const steps = plan.filter((s) =>
    matches(
      label(s.from),
      s.to && label(s.to),
      s.operation,
      actionText(s.action),
      states[s.status],
      s.reason && investigationReason(s.reason),
      ...s.sites.map((site) => site.file),
    ),
  );
  const issues = unresolved.filter((row) =>
    matches(
      row.node && label(row.node),
      row.to && label(row.to),
      row.operation,
      investigationReason(row.code),
      row.code,
    ),
  );
  if (!data.plan && !data.unresolved) return null;
  const completed = plan.filter(
    (s) => s.status === "checked" || s.status === "proposed",
  ).length;
  return (
    <section className="investigation-plan">
      <p className="plan-head">
        <strong>調査計画　{plan.length} 件</strong>
        {!preview && <span>確認済み {completed} 件</span>}
        <span>未解決 {unresolved.length} 件</span>
        {data.rounds !== undefined && <span>最大 {data.rounds} ラウンド</span>}
      </p>
      {preview && (
        <p>
          計画は実行候補です。調査の進み方や上限により、すべては実行されない場合があります。
        </p>
      )}
      {omitted > 0 && <p>全体で {omitted} 件を省略しています。</p>}
      {plan.length + unresolved.length > 0 && (
        <label className="plan-search">
          表示を絞り込む
          <input
            type="search"
            value={query}
            onChange={(e) => search(e.target.value)}
            placeholder="リソース、操作、ファイル、理由"
          />
        </label>
      )}
      <details open={preview && plan.length > 0}>
        <summary>調査項目（{steps.length} 件）</summary>
        <div className="plan-rows">
          {steps.map((row) => (
            <div className="plan-row" key={row.id}>
              <strong>{states[row.status]}</strong>
              <div>
                {label(row.from)}
                {row.to && " → " + label(row.to)}
                <div>
                  {actionText(row.action)}
                  {row.operation && " ・ " + row.operation}
                </div>
                {row.reason && <div>{investigationReason(row.reason)}</div>}
                <Sites sites={row.sites} />
              </div>
            </div>
          ))}
          {!steps.length && <p>該当する調査項目はありません。</p>}
        </div>
      </details>
      <details>
        <summary>未解決事項と理由（{issues.length} 件）</summary>
        <div className="plan-rows">
          {issues.map((row, i) => (
            <div className="plan-row" key={row.id + "-" + i}>
              <strong>未解決</strong>
              <div>
                {row.node ? label(row.node) : "プロジェクト全体"}
                {row.to && " → " + label(row.to)}
                {row.operation && " ・ " + row.operation}
                <div>{investigationReason(row.code)}</div>
              </div>
            </div>
          ))}
          {!issues.length && <p>該当する未解決事項はありません。</p>}
        </div>
      </details>
    </section>
  );
}

const metrics: Record<string, string> = {
  arguments: "引数",
  matches: "一致",
  security_groups: "セキュリティグループ",
  dimensions: "ディメンション",
  indexes: "インデックス",
  mount_targets: "マウントターゲット",
  members: "メンバー",
  zones: "AZ",
  healthy: "正常な対象",
  files: "ファイル",
  configuration_files: "設定ファイル",
  routes: "API ルート",
  proxies: "プロキシ",
  containers: "コンテナ",
  sites: "根拠箇所",
  methods: "メソッド",
  functions: "関数",
  classes: "クラス",
  repositories: "リポジトリ",
};
function outcome(result: Record<string, unknown>) {
  const fields = Object.entries(metrics).flatMap(([key, label]) =>
    typeof result[key] === "number" ? [label + " " + result[key]] : [],
  );
  if (typeof result.operation === "string") fields.unshift(result.operation);
  if (result.explicit_destination === true) fields.push("接続先の指定あり");
  if (result.explicit_destination === false) fields.push("接続先の明示なし");
  if (result.conditional === true) fields.push("条件付き");
  if (result.source_unchanged === true) fields.push("根拠の変更なし");
  if (result.cross_repository === true) fields.push("複数リポジトリを横断");
  if (result.multi_az === true) fields.push("マルチ AZ");
  if (result.has_subnet === true) fields.push("サブネットあり");
  return fields.join(" ・ ") || "確認結果の詳細なし";
}

export function InvestigationHistory({
  data,
  label,
}: {
  data: Investigation;
  label: Label;
}) {
  const steps = new Map(data.plan?.map((step) => [step.id, step]));
  return (
    <details className="usage investigation-history">
      <summary>
        AI調査履歴　{data.history.length} 操作 ・{" "}
        {investigationReason(data.reason)}
        {data.unresolved && " ・ 未解決 " + data.unresolved.length + " 件"}
        {!!data.conflicts && " ・ 競合 " + data.conflicts + " 組"}
        {" ・ " + intentText(data.intent)}
      </summary>
      <InvestigationPlan data={data} label={label} />
      <h3>実行した操作</h3>
      {!data.history.length && <p>記録された操作はありません。</p>}
      {data.history.map((step, i) => {
        const row = step.id ? steps.get(step.id) : undefined;
        return (
          <div className="plan-row" key={i}>
            <strong>第{step.round}回</strong>
            <div>
              {label(step.node)}
              {row?.to && " → " + label(row.to)} ・ {actionText(step.action)}
              {step.model && " ・ " + step.model}
              <div>{outcome(step.result)}</div>
            </div>
          </div>
        );
      })}
    </details>
  );
}

export function ModelUsage({ models }: { models: ModelStats[] }) {
  if (!models.length) return null;
  return (
    <details className="model-usage">
      <summary>モデル別の使用量・費用</summary>
      {models.map((m) => (
        <div className="plan-row" key={m.start_round}>
          <strong>第{m.start_round}回〜</strong>
          <div>
            {m.model} ・ 要求 {m.requests} 件 ・ 試行 {m.api_attempts} 回
            <div>{usageText(m)}</div>
          </div>
        </div>
      ))}
    </details>
  );
}

export function ModelSchedule({ rows }: { rows: ScheduledModel[] }) {
  return (
    <div className="model-usage">
      <strong>使用予定のモデル</strong>
      {rows.map((row) => (
        <div className="plan-row" key={row.start_round}>
          <span>第{row.start_round}回〜</span>
          <div>
            {row.model}
            {row.input_rate && row.output_rate && (
              <div>
                100万トークンあたり　入力 {row.input_rate} USD ・ 出力{" "}
                {row.output_rate} USD
              </div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

type ReviewProps = {
  rows: Proposal[];
  label: Label;
  readOnly: boolean;
  saving?: boolean;
  review?: (index: number, decision: string) => void;
  openResource?: (id: string) => void;
};
const decisions = {
  pending: "未確認",
  approved: "承認済みの推定",
  rejected: "却下",
};
export function ReviewCard({
  rows,
  index,
  label,
  readOnly,
  saving,
  review,
  openResource,
}: ReviewProps & { index: number }) {
  const op = rows[index];
  const decision = op.decision || "pending";
  const peers = op.conflict
    ? rows.filter((item, i) => i !== index && item.conflict === op.conflict)
    : [];
  const origin = label(op.from) + " → " + label(op.to);
  const sites = op.evidence_sites?.length
    ? op.evidence_sites
    : [{ file: op.file, line: op.line }];
  return (
    <div className="review">
      <h3>
        {op.review_edge ? "AI が確認した条件付き関係" : "AI 推定"}　
        {op.operation}
      </h3>
      {openResource ? (
        <button
          type="button"
          className="rel"
          onClick={() => openResource(op.from)}
        >
          {origin}
        </button>
      ) : (
        <p>{origin}</p>
      )}
      <div className="review-meta">
        <strong>{decisions[decision]}</strong>
        {op.confidence && (
          <span>信頼度　{op.confidence === "medium" ? "中" : "低"}</span>
        )}
        {op.model && <span>{op.model}</span>}
        {op.round !== undefined && <span>第{op.round}回</span>}
      </div>
      <Sites sites={sites} />
      {op.conflict && (
        <div className="review-conflict">
          <strong>
            {op.conflict_resolved ? "競合を解消済み" : "競合あり"}
          </strong>
          {peers.map((p, i) => (
            <div key={i}>
              他の候補　{label(p.from)} → {label(p.to)} ・ {p.operation}（
              {decisions[p.decision || "pending"]}）
            </div>
          ))}
          {!readOnly && !op.conflict_resolved && (
            <div>
              分岐により複数の宛先があり得る場合は、未確認のまま保留できます。1
              件を承認すると、他の候補は却下されます。
            </div>
          )}
        </div>
      )}
      {!readOnly && review && (
        <label>
          判定　
          <select
            aria-label={"推定の判定 " + (index + 1)}
            value={decision}
            disabled={saving}
            onChange={(event) => {
              const next = event.target.value;
              const prompt = approvalNotice(rows, index, next, label);
              if (!prompt || window.confirm(prompt)) review(index, next);
            }}
          >
            <option value="pending">未確認</option>
            <option value="approved">承認（推定のまま表示）</option>
            <option value="rejected">却下（非表示）</option>
          </select>
        </label>
      )}
    </div>
  );
}

export function ReviewList(props: ReviewProps) {
  const [filter, setFilter] = useState("all");
  const { rows } = props;
  const conflicts = rows.filter((r) => r.conflict && !r.conflict_resolved);
  const groups = new Set(conflicts.map((r) => r.conflict)).size;
  const visible = rows
    .map((op, index) => ({ op, index }))
    .filter(
      ({ op }) =>
        filter === "all" ||
        (filter === "conflicts"
          ? op.conflict && !op.conflict_resolved
          : (op.decision || "pending") === filter),
    );
  return (
    <>
      <h2>AI 推定　{rows.length} 件</h2>
      <p>
        {rows.some((op) => op.confidence) && "信頼度は根拠の強さの目安です。"}
        承認後も推定として表示します。
      </p>
      <label>
        表示する候補　
        <select value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="all">すべて</option>
          <option value="conflicts">未解消の競合（{groups} 組）</option>
          <option value="pending">未確認</option>
          <option value="approved">承認済み</option>
          <option value="rejected">却下</option>
        </select>
      </label>
      {!visible.length && <p>該当する推定はありません。</p>}
      {visible.map(({ index }) => (
        <ReviewCard key={index} {...props} index={index} />
      ))}
    </>
  );
}
