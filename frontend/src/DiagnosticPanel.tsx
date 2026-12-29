import { sourceReports } from "./analysisSummary";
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
import { useRunLabel } from "./runNavigation";
import { useMemo, useState } from "react";
import type { Graph } from "./model";
import { importance } from "./diagnosticCatalog";
import { findings } from "./diagnostics";
import { DiagnosticOverview } from "./DiagnosticOverview";
import "./diagnostics.css";

type Props = {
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
  const links = useMemo(
    () =>
      node
        ? g.edges.filter((e) => e.source_id === node || e.target_id === node)
            .length
        : 0,
    [node, g],
  );
  const issues = sourceReports(g).find((r) => r.id === repo)?.issues || [];
  const inv = target
    ? (g.targets?.find((t) => t.account + "/" + t.region === target)
        ?.inventory ?? (!g.targets ? g.inventory : undefined))
    : g.inventory;
  const calls =
    area === "AWS 照合"
      ? inv?.failures?.filter((f) => f.type === kind)
      : undefined;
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
          {!!calls?.length && (
            <>
              <dt>対象 API</dt>
              <dd>{Array.from(new Set(calls.map((c) => c.api))).join("、")}</dd>
            </>
          )}
          {node && (
            <>
              <dt>検出済みの接続</dt>
              <dd>{links} 本</dd>
            </>
          )}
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
      {!p.offline && area === "ソース解析" && !!issues.length && (
        <details>
          <summary>ソースの指摘箇所</summary>
          {issues.map((x, i) => (
            <p key={i}>
              {x.file} ・ {x.reason}
            </p>
          ))}
          {issues.length >= 100 && <small>先頭100件まで表示</small>}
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
  const { graph: g, offline } = p;
  const items = useMemo(() => findings(g, offline), [g, offline]);
  const history = useDiagnosticHistory(p.runs, p.id);
  const runLabel = useRunLabel();
  const prev = history.comparison?.previous;
  const older = history.comparison?.earlier;
  const rows = useMemo(
    () => compareFindings(items, g, prev, older),
    [items, g, prev, older],
  );
  const [filter, setFilter] = useState(initialFilters);
  const visible = useMemo(() => filterFindings(rows, filter), [rows, filter]);
  const [selected, pick] = useState<string>();
  const [collapsed, collapse] = useState(new Set<string>());
  const [max, more] = useState(50);
  function update(next: Filters) {
    setFilter(next);
    pick(undefined);
    more(50);
    collapse(new Set());
  }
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
  const active = shown.find((x) => x.key === selected) ?? shown[0];
  function selectRow(r: Entry) {
    pick(r.key);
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
      <div className={"dx-body" + (active ? "" : " dx-empty")}>
        <div className="dx-results">
          <div className="dx-count" role="status">
            診断 {visible.length} / {rows.length} 件
            {prev
              ? " ・ 比較元 " + runLabel(history.base) + " のみの指摘を含む"
              : ""}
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
                      pick(undefined);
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
    </div>
  );
}
