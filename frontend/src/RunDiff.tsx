import { useEffect, useState } from "react";
import { request } from "./settings";

type Change = {
  key: string[];
  status: string;
  before: string | null;
  after: string | null;
};

const labels: Record<string, string> = {
  added: "追加",
  removed: "削除",
  changed: "変更",
};

// The parent keys this view by both runs so a different pair never paints old rows.
export function RunDiff({ base, run }: { base: number; run: number }) {
  const [rows, setRows] = useState<Change[]>();
  const [failure, setFailure] = useState("");
  const [attempt, retry] = useState(0);
  useEffect(() => {
    if (!base || !run || base === run) return;
    const ctrl = new AbortController();
    request<Change[]>("diff/" + base + "/" + run, "GET", undefined, ctrl.signal)
      .then((items) => {
        if (!ctrl.signal.aborted) setRows(items);
      })
      .catch((error) => {
        if (!ctrl.signal.aborted) setFailure(String(error));
      });
    return () => ctrl.abort();
  }, [base, run, attempt]);
  if (!base || base === run)
    return <>比較元となる別の解析履歴を選択してください。</>;
  if (failure)
    return (
      <div role="alert">
        {failure}{" "}
        <button
          onClick={() => {
            setFailure("");
            retry((n) => n + 1);
          }}
        >
          比較を再試行
        </button>
      </div>
    );
  if (!rows) return <p role="status">履歴を比較中…</p>;
  if (!rows.length) return <>比較対象の構成に変更はありません。</>;
  return (
    <>
      {rows.map((d, i) => (
        <p key={i}>
          <b>{labels[d.status]}</b>　
          {d.key.map((s) => s.split("#").pop()).join(" / ")}
          <br />
          {d.before} → {d.after}
        </p>
      ))}
    </>
  );
}
