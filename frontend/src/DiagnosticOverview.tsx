import { useMemo } from "react";
import type { Graph } from "./model";
import { analysisSummary, sourceReports } from "./analysisSummary";
import { sourceTotals } from "./sourceAnalysis";
import { SourceOmissions } from "./SourceCoverage";
import { targetKey } from "./diagnostics";

export function DiagnosticOverview({
  g,
  offline,
  go,
  aws,
  ai,
}: {
  g: Graph;
  offline: boolean;
  go: (n: number) => void;
  aws: boolean;
  ai: boolean;
}) {
  const coverage = g.metadata?.iac_coverage;
  const repos = useMemo(() => sourceReports(g), [g]);
  const app = sourceTotals(repos.flatMap((r) => r.languages));
  const skipped = coverage?.reduce((n, r) => n + r.excluded_files, 0) ?? 0;
  const totals = coverage?.reduce(
    (s, r) => ({ roots: s.roots + r.roots, analyzed: s.analyzed + r.analyzed }),
    { roots: 0, analyzed: 0 },
  );
  const targets =
    g.targets ??
    (g.inventory
      ? [
          {
            account: g.inventory.account,
            region: g.inventory.region,
            inventory: g.inventory,
          },
        ]
      : []);
  const summary = useMemo(() => analysisSummary(g), [g]);
  const recorded = g.metadata?.diagnostics_recorded !== false;
  const issues = g.diagnostics;
  const incomplete =
    issues.some(
      (d) =>
        d.code === "INCOMPLETE" ||
        d.code === "AWS_COVERAGE_MISSING" ||
        d.code === "AWS_TARGET_FAILED",
    ) || targets.some((t) => t.error);
  if (offline)
    return (
      <p className="dx-note">
        自分用 HTML
        には診断コードのみを収録しています。対象・原因・件数の内訳は元の解析履歴で確認してください。
      </p>
    );
  return (
    <>
      {!recorded && (
        <p className="dx-note">
          この履歴には診断の記録がありません。現在の条件で再解析してください。
        </p>
      )}
      <div className="dx-overview" aria-label="解析状況">
        <details>
          <summary>
            構成ファイル
            <b>
              {totals
                ? totals.analyzed +
                  " / " +
                  totals.roots +
                  " ルート解析" +
                  (skipped ? " ・ 除外 " + skipped + " ファイル" : "")
                : "内訳の記録なし"}
            </b>
          </summary>
          {coverage?.map((r) => (
            <div key={r.repository}>
              <b>{r.repository}</b> ・{" "}
              {r.mode === "auto" ? "自動探索" : "指定した範囲"}
              {r.by_kind &&
                (["cfn", "terraform"] as const).map((k) => {
                  const m = r.by_kind![k];
                  return (
                    <p key={k}>
                      {k === "cfn" ? "CloudFormation" : "Terraform"}　
                      {m.analyzed} / {m.roots} ルート解析 ・ 失敗 {m.skipped}
                    </p>
                  );
                })}
              <p>読み取れない候補 {r.excluded_files} ファイル</p>
            </div>
          ))}
          <small>
            対象のルート数を示します。配下の参照や接続がすべて確定したことは示しません。
          </small>
        </details>
        <details>
          <summary>
            アプリケーション
            <b>
              {app.total
                ? app.analyzed + " / " + app.total + " ファイル解析"
                : repos.length
                  ? "対象ファイルなし"
                  : "内訳の記録なし"}
            </b>
          </summary>
          {repos.map((r) => {
            const a = sourceTotals(r.languages);
            return (
              <div key={r.id}>
                <b>{r.id}</b>
                <p>
                  成功 {a.analyzed} ・ 失敗 {a.failed} ・ 未対応 {a.unsupported}{" "}
                  ・ 除外 {a.excluded}
                </p>
                <p>接続検出なし {r.no_connections} 件</p>
                <SourceOmissions repo={r} />
              </div>
            );
          })}
          <button onClick={() => go(6)}>ソース解析の内訳</button>
        </details>
        <details>
          <summary>
            AWS 照合
            <b>
              {incomplete
                ? "未取得あり"
                : targets.length
                  ? targets.length +
                    " 対象 ・ " +
                    (g.targets?.some((t) => t.comparison) || g.comparison
                      ? "照合記録あり"
                      : "取得のみ")
                  : g.comparison
                    ? "保存済みスナップショットと照合"
                    : aws
                      ? "取得結果なし"
                      : "取得記録なし"}
            </b>
          </summary>
          {targets.map((t) => {
            const coverage = Object.values(t.inventory?.coverage ?? {});
            return (
              <div key={targetKey(t)}>
                <b>{targetKey(t)}</b>
                <p>
                  {!t.inventory
                    ? "未取得"
                    : coverage.length
                      ? "取得完了 " +
                        coverage.filter((x) => x === "complete").length +
                        " / " +
                        coverage.length +
                        " 項目"
                      : "取得範囲の記録なし"}
                </p>
                {t.inventory && <CollectedTypes inventory={t.inventory} />}
              </div>
            );
          })}
          <small>未取得・判定不能の対象は、不在と判断できません。</small>
          {aws && <button onClick={() => go(4)}>AWS 照合を開く</button>}
        </details>
        <details>
          <summary>
            AI 解析<b>{summary.state}</b>
          </summary>
          <p>
            {g.ai_usage?.provider}　外部呼び出し {g.ai_usage?.api_attempts ?? 0}{" "}
            回
          </p>
          <p>
            未判定 {summary.pending} ・ 採用 {summary.approved} ・ 却下{" "}
            {summary.rejected} ・ 競合 {summary.conflicts} 組
          </p>
          {summary.unresolved != null && (
            <p>調査の未解決 {summary.unresolved} 件</p>
          )}
          {ai && <button onClick={() => go(5)}>推定の根拠を確認</button>}
        </details>
      </div>
    </>
  );
}

function CollectedTypes({
  inventory,
}: {
  inventory: NonNullable<Graph["inventory"]>;
}) {
  const types = useMemo(() => {
    // Inventory may also include coverage for stack and relation lookups.
    // Display only resource types with complete collection.
    const counts = new Map<string, number>();
    if (!Array.isArray(inventory.items)) return [];
    for (const [kind, state] of Object.entries(inventory.coverage ?? {}))
      if (
        state === "complete" &&
        /^AWS::[A-Za-z0-9]+::[A-Za-z0-9]+$/.test(kind)
      )
        counts.set(kind, 0);
    for (const row of inventory.items)
      if (counts.has(row.type)) counts.set(row.type, counts.get(row.type)! + 1);
    return [...counts].sort(([a], [b]) => a.localeCompare(b));
  }, [inventory]);
  return types.length ? (
    <details>
      <summary>取得済みの種別と件数（{types.length} 種別）</summary>
      {types.map(([kind, count]) => (
        <p key={kind}>
          {kind} ・ {count} 件
        </p>
      ))}
    </details>
  ) : null;
}
