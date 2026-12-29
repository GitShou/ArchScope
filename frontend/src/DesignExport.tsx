import type { useDownload } from "./useDownload";
import { useState } from "react";
import { response } from "./settings";
import { downloadBlob } from "./export";
import type { Drawing } from "./documentData";
import type { Level } from "./share";

export function useDocuments(key: string) {
  const [state, set] = useState<{ key: string; items: Drawing[] }>({
    key,
    items: [],
  });
  if (state.key !== key) set({ key, items: [] });
  const items = state.key === key ? state.items : [];
  function update(next: Drawing[]) {
    set({ key, items: next });
  }
  function add(d: Drawing) {
    if (items.length >= 12) throw Error("一度に追加できる図は12枚までです。");
    update([...items, d]);
  }
  return {
    items,
    add,
    remove: (index: number) => update(items.filter((_, i) => index !== i)),
    clear: () => update([]),
  };
}
export type Documents = ReturnType<typeof useDocuments>;
export function DesignExport({
  run,
  level,
  documents,
  downloads,
  current,
  list,
}: {
  run: number;
  level: Level;
  documents: Documents;
  downloads: ReturnType<typeof useDownload>;
  current: () => Drawing;
  list: boolean;
}) {
  const [paper, size] = useState("A4");
  const { report } = downloads;
  const { items, add, remove, clear } = documents;
  const extensions = {
    xlsx: "Excel",
    pptx: "PowerPoint",
    pdf: "PDF",
    docx: "Word",
    zip: "4形式 ZIP",
  };
  async function save(format: keyof typeof extensions) {
    return downloads.start(extensions[format], async (signal) => {
      const diagrams = items.length ? items : [current()];
      const count = diagrams.reduce(
        (n, d) =>
          n +
          d.nodes.length +
          d.edges.length +
          d.nodes.reduce((k, v) => k + (v.changes?.length || 0), 0),
        0,
      );
      if (
        format !== "xlsx" &&
        (count > 4000 ||
          diagrams.some((d) => d.nodes.length > 250 || d.edges.length > 750))
      )
        throw Error(
          "図は各250件・750接続、資料合計4,000行までです。表示範囲を絞るかExcelを選んでください。",
        );
      if (count > 75000)
        throw Error("合計75,000行までです。出力範囲を分けてください。");
      const res = await response(
        "runs/" + run + "/documents",
        "POST",
        {
          format,
          level,
          paper,
          diagrams,
        },
        signal,
      );
      const blob = await res.blob();
      if (signal.aborted) return;
      downloadBlob(blob, "archscope-" + run + "-" + level + "." + format);
    });
  }
  return (
    <fieldset className="design-docs" disabled={!!downloads.pending}>
      <legend>設計資料</legend>
      <p>
        {items.length
          ? "追加時点の" + items.length + "枚のみを出力します。"
          : list
            ? "現在の一覧と一覧内の関係を出力します。"
            : "表示中の図とその接続を出力します。"}
      </p>
      {level === "local" ? (
        <p>実体IDと設定差分を含みます。</p>
      ) : (
        <p>設定値と実体IDは除外します。</p>
      )}
      {!list && (
        <button
          onClick={() => {
            try {
              add(current());
              report("");
            } catch (e) {
              report(String(e));
            }
          }}
        >
          この図を一括出力に追加
        </button>
      )}
      {items.map((item, i) => (
        <div key={i}>
          <details>
            <summary>
              {item.title} Lv.{item.depth}（{item.nodes.length}件）
            </summary>
            <pre>
              {JSON.stringify(
                { nodes: item.nodes, edges: item.edges },
                null,
                2,
              )}
            </pre>
          </details>
          <button onClick={() => remove(i)}>除外</button>
        </div>
      ))}
      {items.length > 0 && <button onClick={clear}>追加をすべて解除</button>}
      <label>
        用紙{" "}
        <select
          aria-label="設計資料の用紙"
          value={paper}
          onChange={(e) => size(e.target.value)}
        >
          <option>A4</option>
          <option>A3</option>
        </select>
      </label>
      {(Object.keys(extensions) as (keyof typeof extensions)[])
        .filter((f) => !list || items.length || f === "xlsx")
        .map((f) => (
          <button key={f} onClick={() => save(f)}>
            {extensions[f]}
          </button>
        ))}
    </fieldset>
  );
}
