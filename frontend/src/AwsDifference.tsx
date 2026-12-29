import { useMemo, useState } from "react";
import type { Graph } from "./model";
import { resourceContext, graphStacks } from "./stackLabels";
import {
  consoleIndex,
  liveInventory,
  type Comparison,
  type Evidence,
  type Target,
} from "./awsConsole";
import "./awsDifference.css";

type Context = { graph: Graph; target?: Target };
type Inventory = NonNullable<Graph["inventory"]>;
type Pair = { node?: string; type: string; label: string; result: Evidence };

const states = {
  changed: "設定変更",
  not_found: "指定IDなし",
  unknown: "判定不能",
  present: "存在確認",
  unpaired: "管理外候補",
};
type State = keyof typeof states;
const stateKeys = Object.keys(states) as State[];
const stateOf = (x: Evidence): State =>
  Object.hasOwn(states, x.status) ? (x.status as State) : "unknown";

function ConsoleLink({
  href,
  inventory,
}: {
  href?: string;
  inventory: Inventory;
}) {
  if (!href) return null;
  return (
    <div className="aws-console-link">
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        referrerPolicy="no-referrer"
      >
        AWS コンソールで開く
      </a>
      <small>
        {inventory.account} / {inventory.region}
        <br />
        ブラウザーのログイン先をご確認ください。
      </small>
    </div>
  );
}

export function AwsResource({
  graph,
  target,
  row,
}: Context & { row: Comparison }) {
  const link = useMemo(() => consoleIndex(graph, target), [graph, target]);
  const inv = liveInventory(graph, target);
  const type = graph.nodes[row.node]?.type;
  if (!inv || !type) return null;
  return (
    <div className="aws-matches">
      {(row.instances ?? [row]).map((x, index) => (
        <div key={index}>
          {row.instances && (
            <div>
              Plan {index + 1} ・ {states[stateOf(x)]}
            </div>
          )}
          {x.id && <code>{x.id}</code>}
          <ConsoleLink href={link(type, x)} inventory={inv} />
        </div>
      ))}
    </div>
  );
}

function compareRows(graph: Graph, inv: Inventory) {
  const { labels } = graphStacks(graph);
  const byState: Record<State, Pair[]> = {
    changed: [],
    not_found: [],
    present: [],
    unknown: [],
    unpaired: [],
  };
  for (const row of graph.comparison ?? []) {
    const n = graph.nodes[row.node];
    if (!n) continue;
    const label = [resourceContext(n, labels), n.logical_id]
      .filter(Boolean)
      .join(" / ");
    (row.instances ?? [row]).forEach((x, index) => {
      byState[stateOf(x)].push({
        node: row.node,
        label: label + (row.instances ? " ・ Plan " + (index + 1) : ""),
        type: n.type,
        result: x,
      });
    });
  }
  for (const x of inv.unmanaged_candidates ?? []) {
    byState.unpaired.push({
      label: "未照合を含む",
      type: x.type,
      result: { id: x.id, status: "unpaired", changes: {} },
    });
  }
  return byState;
}

function ActualRelations({ inv }: { inv: Inventory }) {
  const [limit, setLimit] = useState(24);
  const rows = inv.relations ?? [];
  const registered = inv.registrations ?? [];
  const total = rows.length + registered.length;
  if (!total) return null;
  return (
    <details>
      <summary>取得したリソース間の関係　{total} 件</summary>
      <p>
        取得時点の設定上の関係です。参照先の存在や通信の成功までは確認していません。
      </p>
      {rows.slice(0, limit).map((entry, i) => (
        <div className="aws-pair" key={i}>
          <div>
            <small>{entry.source_type}</small>
            <br />
            {entry.source_id}
          </div>
          <span>{entry.relation} →</span>
          <div>
            <small>{entry.target_type}</small>
            <br />
            {entry.target_id}
          </div>
        </div>
      ))}
      {registered.slice(0, Math.max(0, limit - rows.length)).map((entry, i) => (
        <div className="aws-pair" key={i}>
          <div>
            <small>ターゲットグループ</small>
            <br />
            {entry.group}
          </div>
          <span>登録 →</span>
          <div>
            <small>インスタンス</small>
            <br />
            {entry.instance}
            {entry.port != null ? " ・ " + entry.port : ""}
          </div>
        </div>
      ))}
      {total > limit && (
        <button onClick={() => setLimit(limit + 24)}>関係をさらに表示</button>
      )}
    </details>
  );
}

function PairRow({
  pair,
  href,
  inv,
  openResource,
}: {
  pair: Pair;
  href?: string;
  inv: Inventory;
  openResource: (id: string) => void;
}) {
  const { node, type, label, result: x } = pair;
  const state = stateOf(x);
  const matched = state === "changed" || state === "present";
  return (
    <div className="aws-pair" data-result={state}>
      <div className="aws-half">
        <small>{type}</small>
        <br />
        {node ? (
          <button title="構成図で確認" onClick={() => openResource(node)}>
            {label}
          </button>
        ) : (
          label
        )}
        {Object.entries(x.changes).map(([field, d]) => (
          <div key={field}>
            {field}　{String(d.design)}
          </div>
        ))}
      </div>
      <span className="aws-connector">
        <b>{states[state]}</b>
        <span aria-hidden="true">{matched ? "→" : "⋯"}</span>
      </span>
      <div className="aws-half">
        {matched || state === "unpaired"
          ? x.id
          : state === "not_found"
            ? "指定した ID が一覧にありません"
            : "実体を特定できません"}
        {!matched && state !== "unpaired" && x.id && <div>指定 ID　{x.id}</div>}
        {Object.entries(x.changes).map(([field, d]) => (
          <div key={field}>
            {field}　{String(d.actual)}
          </div>
        ))}
        <ConsoleLink href={href} inventory={inv} />
      </div>
    </div>
  );
}

function Difference({
  graph,
  target,
  inv,
  openResource,
}: Context & { inv: Inventory; openResource: (id: string) => void }) {
  const rows = useMemo(() => compareRows(graph, inv), [graph, inv]);
  const link = useMemo(() => consoleIndex(graph, target), [graph, target]);
  const [filter, select] = useState<State | "all">("all");
  const [limit, setLimit] = useState(24);
  const all = useMemo(() => stateKeys.flatMap((state) => rows[state]), [rows]);
  const shown = filter === "all" ? all : rows[filter];
  const incomplete = Object.entries(inv.coverage ?? {}).filter(
    ([, value]) => value !== "complete",
  );
  return (
    <section className="aws-difference" aria-label="設計と実 AWS の差分図">
      <h2>IaC と実 AWS の差分図</h2>
      {inv.timestamp && (
        <p>
          取得日時　<time dateTime={inv.timestamp}>{inv.timestamp}</time>
        </p>
      )}
      {!!(incomplete.length || inv.failures?.length) && (
        <details>
          <summary>一部の情報を取得できませんでした</summary>
          {incomplete.map(([type, coverage]) => (
            <div key={type}>
              {type} ・ {coverage}
            </div>
          ))}
          {inv.failures?.map((row, i) => (
            <div key={i}>
              {row.type} ・ {row.api} ・ {row.reason}
            </div>
          ))}
        </details>
      )}
      <div className="aws-counts" role="group" aria-label="比較結果の絞り込み">
        {(["all", ...stateKeys] as const).map((s) => (
          <button
            key={s}
            aria-pressed={filter === s}
            onClick={() => {
              select(s);
              setLimit(24);
            }}
          >
            {s === "all" ? "すべて" : states[s]}{" "}
            {s === "all" ? all.length : rows[s].length}
          </button>
        ))}
      </div>
      <p>
        Plan
        は実体ごとに数えます。管理外候補は設計との対応が取れなかった取得項目です。
      </p>
      {!!shown.length && (
        <div className="aws-pair aws-heading">
          <b>IaC の定義</b>
          <span>照合結果</span>
          <b>実 AWS の取得結果</b>
        </div>
      )}
      {shown.slice(0, limit).map((pair, i) => (
        <PairRow
          key={i}
          pair={pair}
          inv={inv}
          href={link(pair.type, pair.result)}
          openResource={openResource}
        />
      ))}
      {!shown.length && <p>該当する項目はありません。</p>}
      {shown.length > limit && (
        <button onClick={() => setLimit(limit + 24)}>
          比較をさらに表示（残り {shown.length - limit} 件）
        </button>
      )}
      <ActualRelations inv={inv} />
    </section>
  );
}

export function AwsDifference(
  props: Context & { openResource: (id: string) => void },
) {
  const inv = liveInventory(props.graph, props.target);
  if (!inv) return null;
  return (
    <Difference
      {...props}
      inv={inv}
      key={JSON.stringify([inv.account, inv.region, inv.timestamp])}
    />
  );
}
