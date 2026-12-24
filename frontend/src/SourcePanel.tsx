import { useMemo, useState } from "react";
import type { Graph } from "./model";
import { investigationReason } from "./investigation";
import { SourceCoverage } from "./SourceCoverage";
import { SourceFlow } from "./SourceFlow";
import {
  filterFlows,
  flowStatuses,
  flowTitle,
  type ApiFlow,
  type SourceStep,
} from "./sourceAnalysis";
import "./source.css";

type Props = {
  graph: Graph;
  target: string;
  clear: () => void;
  open: (step: SourceStep) => void;
  review: () => void;
};

function RelatedAI({
  graph,
  review,
  flow,
}: Pick<Props, "graph" | "review"> & { flow?: ApiFlow }) {
  const nodes = new Set(flow?.steps.map((s) => s.node).filter(Boolean));
  const relevant = (id?: string) => !flow || (!!id && nodes.has(id));
  const proposals = (graph.inferred ?? []).filter((p) => {
    if (p.decision === "rejected") return false;
    if (
      flow &&
      ["AppApiTarget", "AppDatabaseTarget", "AppSdkTarget"].includes(
        p.operation,
      )
    )
      return p.reference === flow.id;
    return relevant(p.from) || relevant(p.to);
  });
  const unresolved =
    graph.investigation?.unresolved?.filter(
      (issue) => relevant(issue.node) || relevant(issue.to),
    ) ?? [];
  const reasons = Array.from(
    new Set(unresolved.map((issue) => investigationReason(issue.code))),
  );
  return (
    <div className="source-ai">
      <h3>{flow ? "関連リソースの AI 推定" : "AI による補助解析"}</h3>
      {proposals.length > 0 ? (
        <>
          <p>
            静的な接続とは別に、却下されていない推定が {proposals.length}{" "}
            件あります。
          </p>
          <button onClick={review}>AI 推定で根拠を確認</button>
        </>
      ) : graph.investigation || graph.ai_usage || graph.inferred?.length ? (
        <p>該当する推定はありません。</p>
      ) : (
        <p>
          静的解析で接続を検出できない場合は、「AWS・AI 設定」の「AI
          による補助解析」で「自律調査（単一対象）」を選び、調査対象をプレビューできます。
        </p>
      )}
      {!!reasons.length && <p>調査の未解決事項　{reasons.join(" ・ ")}</p>}
    </div>
  );
}

export function SourcePanel({ graph, target, clear, open, review }: Props) {
  const report =
    graph.application?.version === 1 ? graph.application : undefined;
  const [status, setStatus] = useState("");
  const [query, search] = useState("");
  const [choice, select] = useState("");
  const [diagram, showSequence] = useState(false);
  const [limit, setLimit] = useState(40);
  const matches = useMemo(
    () => filterFlows(report?.flows ?? [], query, "", target),
    [report, query, target],
  );
  if (!report)
    return (
      <article>
        この解析履歴にはソース解析の内訳がありません。「解析を実行」で新しい結果を作成してください。
      </article>
    );
  const rows = status
    ? matches.filter((row) => row.status === status)
    : matches;
  const flow = rows.find((r) => r.id === choice) ?? rows[0];
  const counts = new Map<string, number>();
  for (const row of matches)
    counts.set(row.status, (counts.get(row.status) ?? 0) + 1);
  const totals = report.flows.length;
  const node = graph.nodes[target];
  function reset() {
    clear();
    select("");
    search("");
    setStatus("");
    setLimit(40);
  }
  return (
    <div className="source-panel">
      <SourceCoverage report={report} />
      <section aria-label="API と呼び出し経路">
        <div className="source-toolbar">
          <h2>API と呼び出し経路</h2>
          <span role="status">
            {rows.length} / {totals} 件
          </span>
        </div>
        {graph.diagnostics.some((d) =>
          ["APPLICATION_LIMIT", "APPLICATION_INCOMPLETE"].includes(d.code),
        ) && (
          <p className="source-note">
            解析の上限または読み取り失敗により、一部の経路は確認できていません。「診断」も確認してください。
          </p>
        )}
        {!totals ? (
          <p>
            対象の API
            や呼び出し経路を特定できませんでした。ファイルの内訳と「診断」を確認してください。
          </p>
        ) : (
          <>
            <p>
              OpenAPI と実装のメソッド・パスを照合します。同じ API
              でも呼び出し元が異なる経路は別々に表示します。
            </p>
            <div className="source-toolbar">
              <input
                type="search"
                aria-label="API・呼び出し元を検索"
                placeholder="メソッド・パス・ファイル・リポジトリ"
                value={query}
                onChange={(e) => {
                  search(e.target.value);
                  setLimit(40);
                  select("");
                }}
              />
              <select
                aria-label="仕様・接続の状態"
                value={status}
                onChange={(e) => {
                  setStatus(e.target.value);
                  setLimit(40);
                  select("");
                }}
              >
                <option value="">すべての状態</option>
                {Object.entries(flowStatuses).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}（{counts.get(k) ?? 0}）
                  </option>
                ))}
              </select>
              {node && <span>対象　{node.logical_id}</span>}
              {!!(query || target || status) && (
                <button onClick={reset}>絞り込みを解除</button>
              )}
            </div>
            {!flow && <p>条件に一致する経路がありません。</p>}
          </>
        )}
        {flow && (
          <div className="source-browser">
            <div className="source-menu" aria-label="経路一覧" role="group">
              {rows.slice(0, limit).map((row, i) => {
                const origin = row.steps[0];
                return (
                  <button
                    key={row.id}
                    aria-pressed={row === flow}
                    onClick={() => select(row.id)}
                  >
                    <small>
                      {i + 1}　{flowStatuses[row.status]}
                    </small>
                    <span>{flowTitle(row)}</span>
                    {origin && (
                      <small>
                        {origin.repository}　{origin.file}
                        {origin.line > 0 ? ":" + origin.line : ""}
                      </small>
                    )}
                  </button>
                );
              })}
              {limit < rows.length && (
                <button onClick={() => setLimit(limit + 40)}>
                  次の経路を表示
                </button>
              )}
            </div>
            <div className="source-detail">
              <div className="source-toolbar">
                <h3>{flowTitle(flow)}</h3>
                <span>{flowStatuses[flow.status]}</span>
                <div className="source-toggle">
                  <button
                    aria-pressed={!diagram}
                    onClick={() => showSequence(false)}
                  >
                    処理フロー
                  </button>
                  <button
                    aria-pressed={diagram}
                    onClick={() => showSequence(true)}
                  >
                    シーケンス図
                  </button>
                </div>
              </div>
              <SourceFlow
                key={flow.id}
                graph={graph}
                flow={flow}
                open={open}
                diagram={diagram}
              />
              <RelatedAI graph={graph} review={review} flow={flow} />
            </div>
          </div>
        )}
        {!totals && <RelatedAI graph={graph} review={review} />}
      </section>
    </div>
  );
}
