import { useMemo, useState, useEffect } from "react";
import { request } from "./settings";
import type { Graph } from "./model";
import {
  fields,
  keys,
  differences,
  initialFilters,
  type Entry,
  type Filters,
} from "./diagnosticHistory";
import { runStamp, type Run } from "./useAnalysis";
import { useRunLabel } from "./runNavigation";

type Comparison = {
  id: number;
  previous?: Graph;
  earlier?: Graph;
  error?: boolean;
};
export function useDiagnosticHistory(runs: Run[], id: number, initialBase = 0) {
  const prior = runs.filter((r) => r.id < id);
  const [base, setBase] = useState(initialBase);
  const [comparison, set] = useState<Comparison>();
  const earlier = base ? prior.find((r) => r.id < base)?.id : undefined;
  useEffect(() => {
    if (!base) {
      set(undefined);
      return;
    }
    const controller = new AbortController();
    const load = (n: number) =>
      request<Graph>("runs/" + n, "GET", undefined, controller.signal);
    Promise.all([
      load(base),
      earlier ? load(earlier).catch(() => undefined) : undefined,
    ])
      .then(([previous, older]) => {
        if (!controller.signal.aborted)
          set({ id: base, previous, earlier: older });
      })
      .catch(() => {
        if (!controller.signal.aborted) set({ id: base, error: true });
      });
    return () => controller.abort();
  }, [base, earlier]);
  return {
    prior,
    base,
    setBase,
    earlier,
    comparison: base && comparison?.id === base ? comparison : undefined,
  };
}
export function DiagnosticFilters({
  rows,
  filter,
  update,
  history,
}: {
  rows: Entry[];
  filter: Filters;
  update: (next: Filters) => void;
  history: ReturnType<typeof useDiagnosticHistory>;
}) {
  const { prior, base, setBase, earlier, comparison } = history;
  const runLabel = useRunLabel();
  const values = useMemo(
    () =>
      keys.map((k) => ({
        k,
        options:
          k === "change" && comparison?.previous
            ? differences
            : Array.from(new Set(rows.map((r) => r[k]).filter(Boolean))).sort(
                (a, b) => a.localeCompare(b, "ja", { numeric: true }),
              ),
      })),
    [rows, comparison],
  );
  return (
    <>
      <div className="dx-toolbar">
        <input
          type="search"
          aria-label="診断を検索"
          placeholder="名前・ファイル・コードを検索"
          value={filter.query}
          onChange={(e) => update({ ...filter, query: e.target.value })}
        />
        {values.map(({ k, options }) =>
          !options.length && !filter[k] ? null : (
            <select
              key={k}
              aria-label={fields[k]}
              value={filter[k]}
              onChange={(e) => update({ ...filter, [k]: e.target.value })}
            >
              <option value="">{fields[k]} ・ すべて</option>
              {filter[k] && !options.includes(filter[k]) && (
                <option value={filter[k]}>{filter[k]}（該当なし）</option>
              )}
              {options.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
          ),
        )}
        <select
          aria-label="並べ替え"
          value={filter.sort}
          onChange={(e) => update({ ...filter, sort: e.target.value })}
        >
          <option value="">重要度順</option>
          <option value="name">対象名順</option>
          <option value="count">発生回数順</option>
        </select>
        <select
          aria-label="まとめ方"
          value={filter.group}
          onChange={(e) => update({ ...filter, group: e.target.value })}
        >
          <option value="">まとめない</option>
          <option value="cause">原因別</option>
          <option value="service">サービス別</option>
          <option value="stack">スタック別</option>
        </select>
        <button onClick={() => update(initialFilters)}>条件をクリア</button>
        {!!prior.length && (
          <label>
            比較元　
            <select
              aria-label="比較元"
              value={base}
              onChange={(e) => {
                setBase(+e.target.value);
                update(initialFilters);
              }}
            >
              <option value={0}>比較しない</option>
              {prior.map((r) => (
                <option key={r.id} value={r.id}>
                  {runLabel(r.id)}　{runStamp(r)}
                  {r.partial ? " ・部分" : ""}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {!!base && (
        <div className="dx-comparison" role="status">
          {comparison?.error ? (
            "比較元を読み込めません。現在の診断だけを表示しています。"
          ) : !comparison ? (
            "比較元を確認中…"
          ) : (
            <>
              <div>
                {differences.map((k) => (
                  <button
                    key={k}
                    aria-pressed={filter.change === k}
                    onClick={() =>
                      update({
                        ...filter,
                        change: filter.change === k ? "" : k,
                      })
                    }
                  >
                    {k} {rows.filter((r) => r.change === k).length}
                  </button>
                ))}
              </div>
              <small>
                {runLabel(base)}{" "}
                との比較です。対象外や不完全な範囲は未確認です。
                {comparison.earlier && earlier
                  ? "再発は " +
                    runLabel(earlier) +
                    " にあり、比較元になかった指摘です。"
                  : earlier
                    ? "比較元より前の履歴を取得できず、再発は未判定です。"
                    : "比較元より前の記録がなく、再発は未判定です。"}
              </small>
            </>
          )}
        </div>
      )}
    </>
  );
}
