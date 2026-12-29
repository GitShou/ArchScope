import { useRunLabel } from "./runNavigation";
import { useMemo, useRef } from "react";
import { createPortal } from "react-dom";
import type { Graph } from "./model";
import { analysisSummary } from "./analysisSummary";
import "./analysisSummary.css";

export function AnalysisGuide({
  graph,
  id,
  go,
  review,
  aws,
  registered,
  mcp,
  adjust,
  settings,
  busy,
}: {
  graph: Graph;
  id: number;
  go: (n: number) => void;
  review: boolean;
  aws: boolean;
  registered: boolean;
  mcp: boolean;
  adjust: () => void;
  settings: () => void;
  busy: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const s = useMemo(() => analysisSummary(graph), [graph]);
  const runLabel = useRunLabel();
  function action(fn: () => void) {
    dialog.current?.close();
    fn();
  }
  return (
    <>
      <button onClick={() => dialog.current?.showModal()}>解析の内訳</button>
      {createPortal(
        <dialog ref={dialog} className="analysis-guide" aria-label="解析の内訳">
          <div>
            <h2>解析 {runLabel(id)} の内訳</h2>
            <button onClick={() => dialog.current?.close()}>閉じる</button>
          </div>
          <p>
            {graph.metadata?.partial ? "部分解析 ・ " : ""}
            フィルター適用前の結果です。設定を変更しても、この解析回の記録は変わりません。
          </p>
          <article>
            <h3>ソースと IaC</h3>
            <p>
              リソース {s.resources} 件 ・ 静的な関係 {s.relations} 件 ・
              コード上の操作 {s.operations} 件
            </p>
            <button onClick={() => action(() => go(6))}>
              ソースの根拠を確認
            </button>
            <button onClick={() => action(() => go(3))}>
              診断 {s.diagnostics} 件
            </button>
          </article>
          {aws && (
            <article>
              <h3>AWS 照合</h3>
              <p>
                {s.comparison === undefined
                  ? "照合結果なし ・ 取得状況を確認してください。"
                  : "照合 " +
                    s.comparison +
                    " 件 ・ 設定変更 " +
                    s.changed +
                    " 件 ・ 判定不能 " +
                    s.unknown +
                    " 件"}
              </p>
              {s.instances > 0 && (
                <p>
                  個別照合 {s.instances} 件 ・ 設定変更 {s.instanceChanges} 件
                  ・ 判定不能 {s.instanceUnknown} 件
                </p>
              )}
              <button onClick={() => action(() => go(4))}>
                選択中の照合先を確認
              </button>
            </article>
          )}
          <article>
            <h3>内蔵 AI と推定の判定</h3>
            <p>
              {s.state}　{graph.ai_usage?.provider}　
              {graph.ai_usage?.api_attempts ?? 0} 回
            </p>
            <p>
              未判定 {s.pending} 件 ・ 採用 {s.approved} 件 ・ 却下 {s.rejected}{" "}
              件 ・ 競合 {s.conflicts} 組
              {s.unresolved != null &&
                " ・ 調査の未解決 " + s.unresolved + " 件"}
            </p>
            <p>
              推定は採用後も実通信の証明にはなりません。候補がない場合はソースの検出範囲と診断を確認してください。
            </p>
            {review && (
              <button onClick={() => action(() => go(5))}>
                推定の根拠と採否を確認
              </button>
            )}
            <button disabled={busy} onClick={() => action(settings)}>
              連携設定を確認
            </button>
          </article>
          <article>
            <h3>図の調整と MCP</h3>
            {registered ? (
              <>
                <p>
                  {mcp
                    ? "MCP 利用設定あり。"
                    : "MCP は無効です。手動で調整できます。"}
                  システム構成図の Lv.2
                  でカードを選び、「図を調整」を開きます。MCP
                  は選択範囲を共有した場合だけ配置案を受け取ります。解析結果や推定の採否には影響しません。
                </p>
                <button disabled={busy} onClick={() => action(adjust)}>
                  非表示を解除して Lv.2 へ
                </button>
              </>
            ) : (
              <p>登録プロジェクトで図の調整と MCP 共有を利用できます。</p>
            )}
          </article>
        </dialog>,
        document.body,
      )}
    </>
  );
}
