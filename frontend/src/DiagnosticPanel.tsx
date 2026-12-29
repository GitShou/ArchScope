import { DiagnosticEvidence } from "./DiagnosticEvidence";
import { DiagnosticFilters, useDiagnosticHistory } from "./DiagnosticFilters";
import {
  initialFilters,
  filterFindings,
  compareFindings,
  groupKey,
  diagnosticPage,
  type Filters,
  type Entry,
} from "./diagnosticHistory";
import type { Run } from "./useAnalysis";
import { remember, useRunLabel } from "./runNavigation";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Graph } from "./model";
import { importance } from "./diagnosticCatalog";
import { findings } from "./diagnostics";
import { DiagnosticOverview } from "./DiagnosticOverview";
import "./diagnostics.css";

type Cursor = {
  base: number;
  filter: Filters;
  selected?: Pick<Entry, "key" | "identity">;
  collapsed: Set<string>;
  max: number;
  top: number;
};

// Retain only display state for recent runs. Refetch comparison results on
// return, since the user may have reviewed a proposal in another tab.
export function useDiagnosticCursor(view: string | undefined, id: number) {
  const cursors = useRef(new Map<string, Cursor>());
  const key = JSON.stringify([view, id]);
  return useMemo(
    () => ({
      key,
      read: () => cursors.current.get(key),
      save: (entry: Cursor) => {
        cursors.current = remember(cursors.current, key, entry);
      },
    }),
    [key],
  );
}

type Props = {
  cursor: ReturnType<typeof useDiagnosticCursor>;
  graph: Graph;
  id: number;
  runs: Run[];
  offline: boolean;
  aws: boolean;
  ai: boolean;
  go: (tab: number, target?: string) => void;
  locate: (node: string) => void;
  details: (node: string) => void;
  settings: () => void;
  investigate: (node: string) => void;
  disabled: boolean;
};
function DiagnosticDetail({
  item,
  actions: p,
}: {
  item: Entry;
  actions: Props;
}) {
  const { d, node, label, kind, location, stackName, repo, area, target } =
    item;
  const g = p.graph;
  const unresolved = node
    ? g.investigation?.unresolved?.filter(
        (x) => x.node === node || x.to === node,
      )
    : undefined;
  const proposed = node
    ? g.inferred?.filter((x) => x.from === node || x.to === node)
    : undefined;
  const issues = item.sourceIssues;
  const inv = target
    ? (g.targets?.find((t) => t.account + "/" + t.region === target)
        ?.inventory ?? (!g.targets ? g.inventory : undefined))
    : g.inventory;
  const failures =
    d.code === "INCOMPLETE" && Array.isArray(inv?.failures)
      ? inv.failures.filter((f) => f.type === kind)
      : [];
  const calls = failures.filter((f) => f.reason === d.reason);
  const collected = useMemo(() => {
    if (area !== "AWS 照合" || !kind || !inv) return;
    const coverage = inv.coverage?.[kind];
    if (!coverage) return "取得記録なし";
    if (coverage !== "complete") return "未取得または一部のみ取得";
    if (!Array.isArray(inv.items)) return "取得完了（件数の記録なし）";
    return (
      "取得完了 ・ " +
      inv.items.filter((row) => row.type === kind).length +
      " 件"
    );
  }, [area, kind, inv]);
  return (
    <aside aria-label="診断の詳細" className="dx-detail" tabIndex={-1}>
      {item.past && (
        <p className="dx-note">
          比較元の診断です。現在の構成への移動はできません。
        </p>
      )}
      <div className="dx-kicker">
        <span className="dx-badge" data-tier={item.severity}>
          {item.severity}
        </span>
        {area}
      </div>
      <h3>{item.title}</h3>
      {item.reason && <p className="dx-reason">{item.reason}</p>}
      {!p.offline && (
        <dl>
          {repo && (
            <>
              <dt>リポジトリ</dt>
              <dd>{repo}</dd>
            </>
          )}
          {stackName && (
            <>
              <dt>スタック</dt>
              <dd>{stackName}</dd>
            </>
          )}
          {node && (
            <>
              <dt>リソース</dt>
              <dd>{label}</dd>
            </>
          )}
          {item.parameter && (
            <>
              <dt>パラメータ</dt>
              <dd>{item.parameter}</dd>
            </>
          )}
          {kind && (
            <>
              <dt>種別</dt>
              <dd>{kind}</dd>
            </>
          )}
          {location && (
            <>
              <dt>定義元</dt>
              <dd>{location}</dd>
            </>
          )}
          {target && (
            <>
              <dt>AWS 対象</dt>
              <dd>{target}</dd>
            </>
          )}
          {calls.length > 0 && (
            <>
              <dt>対象 API</dt>
              <dd>{Array.from(new Set(calls.map((c) => c.api))).join("、")}</dd>
            </>
          )}
          {calls.length === 0 && failures.length > 0 && (
            <>
              <dt>対象 API</dt>
              <dd>
                この指摘との対応は未確認です。AWS 照合で失敗した API
                を確認してください。
              </dd>
            </>
          )}
          {collected && (
            <>
              <dt>種別の取得</dt>
              <dd>{collected}</dd>
            </>
          )}
          <DiagnosticEvidence graph={g} item={item} locate={p.locate} />
          {(d.count ?? 0) > 0 && (
            <>
              <dt>
                {d.code === "TF_DIAGNOSTICS_TRUNCATED"
                  ? "省略回数"
                  : "集約前の件数"}
              </dt>
              <dd>{d.count}</dd>
            </>
          )}
        </dl>
      )}
      <h4>構成図への影響</h4>
      <p>{item.impact}</p>
      <h4>次の操作 ・ {item.action}</h4>
      <p>{item.remedy}</p>
      {!p.offline &&
        area === "ソース解析" &&
        (issues.length > 0 || !!d.count) && (
          <details>
            <summary>ソースの指摘箇所</summary>
            {issues.map((x, i) => (
              <p key={i}>
                {x.file} ・ {x.reason}
              </p>
            ))}
            {d.count && d.count > issues.length && (
              <small>
                この指摘のうち {d.count - issues.length}{" "}
                件はファイルの記録を省略しています。
              </small>
            )}
          </details>
        )}
      {node && !p.offline && (!!proposed?.length || !!unresolved?.length) && (
        <>
          <h4>このリソースの AI 調査</h4>
          <p>
            未解決 {unresolved?.length ?? 0} 件 ・ 推定 {proposed?.length ?? 0}{" "}
            件
          </p>
          <p>推定は採用後も実通信の証明にはなりません。</p>
          {!item.past && p.ai && (
            <button onClick={() => p.go(5)}>推定の根拠と採否を確認</button>
          )}
        </>
      )}
      {!item.past && (
        <div className="dx-actions">
          {node && (
            <>
              <button className="primary" onClick={() => p.locate(node)}>
                構成図で表示
              </button>
              <button onClick={() => p.details(node)}>リソース詳細</button>
              {!p.offline && (
                <button
                  disabled={p.disabled}
                  onClick={() => p.investigate(node)}
                >
                  AI 調査の対象に指定
                </button>
              )}
            </>
          )}
          {area === "AWS 照合" && p.aws && (
            <button onClick={() => p.go(4, target)}>AWS 照合を開く</button>
          )}
          {area === "ソース解析" && !p.offline && (
            <button onClick={() => p.go(6)}>ソース解析を開く</button>
          )}
          {area === "AI 推定" && p.ai && (
            <button onClick={() => p.go(5)}>AI 推定を開く</button>
          )}
          {(area === "AI 推定" || area === "AWS 照合") && !p.offline && (
            <button disabled={p.disabled} onClick={p.settings}>
              AWS・AI 設定
            </button>
          )}
        </div>
      )}
      <details className="dx-tech">
        <summary>技術情報</summary>
        <p>
          <code>{d.code}</code>
        </p>
        {d.reason && <p>理由　{d.reason}</p>}
        {d.scope && <p>対象　{d.scope}</p>}
        {d.entity_id && <p>内部 ID　{d.entity_id}</p>}
        {d.path && <p>定義位置　{d.path}</p>}
      </details>
    </aside>
  );
}

export function DiagnosticPanel(p: Props) {
  const { graph: g, offline, cursor } = p;
  const [initial] = useState(() => {
    const saved = cursor.read();
    if (saved?.base && !p.runs.some((r) => r.id === saved.base && r.id < p.id))
      return undefined;
    return saved;
  });
  const items = useMemo(() => findings(g, offline), [g, offline]);
  const history = useDiagnosticHistory(p.runs, p.id, initial?.base);
  const loading = !!history.base && !history.comparison;
  const runLabel = useRunLabel();
  const prev = history.comparison?.previous;
  const older = history.comparison?.earlier;
  const rows = useMemo(
    () => compareFindings(items, g, prev, older),
    [items, g, prev, older],
  );
  const [filter, setFilter] = useState(initial?.filter ?? initialFilters);
  const visible = useMemo(() => filterFindings(rows, filter), [rows, filter]);
  const [selected, pick] = useState<Cursor["selected"]>(initial?.selected);
  const [collapsed, collapse] = useState(
    initial?.collapsed ?? new Set<string>(),
  );
  const [max, more] = useState(initial?.max ?? 50);
  const list = useRef<HTMLDivElement>(null);
  const pendingTop = useRef(initial?.top);
  useLayoutEffect(() => {
    const el = list.current;
    if (!loading && el && pendingTop.current !== undefined) {
      el.scrollTop = pendingTop.current;
      pendingTop.current = undefined;
    }
    return () =>
      cursor.save({
        base: history.base,
        filter,
        selected,
        collapsed,
        max,
        top: pendingTop.current ?? el?.scrollTop ?? 0,
      });
  }, [cursor, history.base, loading, filter, selected, collapsed, max]);
  function update(next: Filters) {
    pendingTop.current = 0;
    setFilter(next);
    pick(undefined);
    more(50);
    collapse(new Set());
  }
  useLayoutEffect(() => {
    if (history.comparison?.error) update(initialFilters);
  }, [history.comparison?.error]);
  const groups = useMemo(() => {
    const groups = new Map<string, Entry[]>();
    for (const r of visible) {
      const key = groupKey(r, filter.group);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(r);
    }
    return groups;
  }, [visible, filter.group]);
  const { page, hasMore } = useMemo(
    () => diagnosticPage(groups, collapsed, max),
    [groups, collapsed, max],
  );
  const shown = page.flatMap((group) => group.buttons);
  const active =
    shown.find(
      (x) => x.key === selected?.key && x.identity === selected.identity,
    ) ?? shown[0];
  function selectRow(r: Entry) {
    pick({ key: r.key, identity: r.identity });
    if (window.matchMedia("(max-width:760px)").matches)
      requestAnimationFrame(() =>
        document.querySelector<HTMLElement>(".dx-detail")?.focus(),
      );
  }
  return (
    <div className="dx">
      <div className="dx-header">
        <div>
          <h3>{g.metadata?.partial ? "部分解析" : "解析結果の確認"}</h3>
          {g.metadata?.partial ? (
            <p>
              未解析の範囲があります。図にないリソースの不在や削除は判断できません。
            </p>
          ) : (
            <p>
              解析回全体の記録です。図の非表示条件や選択中のリポジトリには連動しません。
            </p>
          )}
        </div>
        <div className="dx-stats">
          <small>今回の診断　全 {items.length} 件</small>
          {importance.map((level) => (
            <div key={level} data-tier={level}>
              <span>{level}</span>
              <b>{items.filter((r) => r.severity === level).length}</b>
            </div>
          ))}
        </div>
      </div>
      <DiagnosticOverview
        g={g}
        offline={offline}
        go={p.go}
        ai={p.ai}
        aws={p.aws}
      />
      <DiagnosticFilters
        rows={rows}
        history={history}
        filter={filter}
        update={update}
      />
      {!loading && (
        <div className={"dx-body" + (active ? "" : " dx-empty")}>
          <div className="dx-results" ref={list}>
            <div className="dx-count" role="status">
              条件に一致 {visible.length} / {rows.length} 件
              {prev
                ? " ・ 比較元 " + runLabel(history.base) + " のみの指摘を含む"
                : " ・ 今回の診断"}
            </div>
            {page.map(({ name, buttons, total, hidden }) => {
              return (
                <div key={name}>
                  {name && (
                    <button
                      className="dx-group"
                      aria-expanded={!hidden}
                      onClick={() => {
                        const next = new Set(collapsed);
                        if (hidden) next.delete(name);
                        else next.add(name);
                        if (
                          hidden ||
                          !active ||
                          groupKey(active, filter.group) !== name
                        ) {
                          if (active)
                            pick({
                              key: active.key,
                              identity: active.identity,
                            });
                        } else {
                          pick(undefined);
                          pendingTop.current = 0;
                        }
                        collapse(next);
                      }}
                    >
                      {hidden ? "▶" : "▼"} {name} （{total} 件）
                    </button>
                  )}
                  {!hidden &&
                    buttons.map((r) => (
                      <button
                        key={r.key}
                        className="dx-row"
                        aria-pressed={active === r}
                        onClick={() => selectRow(r)}
                      >
                        <span className="dx-badge" data-tier={r.severity}>
                          {r.severity}
                        </span>
                        <span>
                          {r.change && (
                            <em>
                              {r.change}
                              {r.past ? " ・ 比較元" : ""}
                            </em>
                          )}
                          <b>{r.title}</b>
                          {r.reason && <span> ・ {r.reason}</span>}
                          <small>
                            {[
                              r.label,
                              r.caption !== r.label ? r.caption : "",
                              r.location !== r.label ? r.location : "",
                            ]
                              .filter(Boolean)
                              .join("　")}
                          </small>
                        </span>
                        <span className="dx-count-tag">
                          {r.d.count && r.d.count > 1 ? "× " + r.d.count : ""}
                        </span>
                      </button>
                    ))}
                </div>
              );
            })}
            {hasMore && (
              <button onClick={() => more(max + 50)}>さらに表示</button>
            )}
            {!visible.length && (
              <div className="dx-no-results">
                {rows.length
                  ? "条件に一致する診断はありません。"
                  : g.metadata?.diagnostics_recorded === false
                    ? "診断の記録なし"
                    : g.metadata?.partial
                      ? "記録された診断は0件です。未解析の範囲があります。"
                      : "記録された診断は0件です。"}
                {!rows.length && (
                  <p>
                    未実行の機能や未取得の範囲もあるため、上の解析状況をご確認ください。
                  </p>
                )}
              </div>
            )}
          </div>
          {active && (
            <DiagnosticDetail
              key={active.key}
              item={active}
              actions={active.past && prev ? { ...p, graph: prev } : p}
            />
          )}
        </div>
      )}
    </div>
  );
}
