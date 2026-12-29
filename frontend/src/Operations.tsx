import { useRunLabel } from "./runNavigation";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { downloadBlob } from "./export";
import { request } from "./settings";
import { cacheUsage, diagnostics, jobStates } from "./operationModel";
import "./operations.css";

type Report = ReturnType<typeof diagnostics>;

function size(bytes: number) {
  const unit = bytes < 1024 ? 0 : bytes < 1024 * 1024 ? 1 : 2;
  return (
    (bytes / 1024 ** unit).toLocaleString("ja-JP", {
      maximumFractionDigits: 2,
    }) +
    " " +
    ["B", "KiB", "MiB"][unit]
  );
}

function save(report: Report) {
  downloadBlob(
    new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }),
    "archscope-diagnostics.json",
  );
}

function Log({ report }: { report: Report }) {
  const runLabel = useRunLabel();
  return (
    <>
      <div className="ops-actions">
        <h3>実行ログ</h3>
        <button onClick={() => save(report)}>実行ログ JSON を保存</button>
      </div>
      <p>
        直近20件までの実行記録とキャッシュ使用量を保存できます。設定値、パス、解析内容は含みません。
      </p>
      {!report.events.length ? (
        <p>まだ実行記録はありません。</p>
      ) : (
        <div className="ops-log">
          <table aria-label="実行記録">
            <thead>
              <tr>
                <th>開始日時</th>
                <th>結果・段階</th>
                <th>所要時間</th>
                <th>解析 / 再利用</th>
                <th>履歴</th>
              </tr>
            </thead>
            <tbody>
              {report.events.map((event) => {
                const finished =
                  event.status !== "running" && event.code !== "SERVER_RESTART";
                return (
                  <tr key={event.job}>
                    <td>
                      <time dateTime={event.stamp}>
                        {new Date(event.stamp).toLocaleString("ja-JP")}
                      </time>
                    </td>
                    <td>
                      <b>{jobStates[event.status]}</b> {event.stage}
                      {event.code && (
                        <div>
                          {event.code === "SERVER_RESTART"
                            ? "サーバー再起動"
                            : event.code}
                        </div>
                      )}
                    </td>
                    <td>
                      {finished
                        ? event.duration_ms.toLocaleString("ja-JP") + " ms"
                        : "—"}
                    </td>
                    <td>
                      {finished ? event.analysed + " / " + event.reused : "—"}
                    </td>
                    <td>{event.run ? runLabel(event.run) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p>
        サーバー再起動後は画面を再読み込みしてください。中断した最新の解析に「再開」が表示されれば、同じ条件でやり直せます。表示されない場合は、履歴と
        AWS・AI の設定を確認して再実行してください。
      </p>
    </>
  );
}

export function Operations({ busy, stage }: { busy: boolean; stage?: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [report, set] = useState<Report>();
  const [pending, wait] = useState(false);
  const [confirm, ask] = useState(false);
  const [error, fail] = useState("");
  const [cleared, done] = useState(false);
  const version = useRef(0);
  const deleting = useRef(false);

  async function refresh() {
    // Reopening during DELETE must not replace its result with an older GET.
    if (deleting.current) return;
    const current = ++version.current;
    wait(true);
    ask(false);
    fail("");
    done(false);
    set(undefined);
    try {
      const data = await Promise.all([request("cache"), request("jobs/log")]);
      if (current === version.current) set(diagnostics(...data));
    } catch {
      if (current === version.current)
        fail(
          "運用情報を取得できません。サーバーとプロジェクトの状態を確認して更新してください。",
        );
    } finally {
      if (current === version.current) wait(false);
    }
  }
  useEffect(() => {
    if (dialog.current?.open) void refresh();
  }, [busy, stage]);
  async function clear() {
    if (!report || busy || pending || !confirm) return;
    deleting.current = true;
    const current = ++version.current;
    wait(true);
    ask(false);
    fail("");
    try {
      const cache = cacheUsage(await request("cache", "DELETE"));
      if (current === version.current) {
        set({ ...report, cache });
        done(true);
      }
    } catch {
      if (current === version.current) {
        set(undefined);
        fail(
          "削除結果を確認できません。解析の終了とサーバーの状態を確認して更新してください。",
        );
      }
    } finally {
      deleting.current = false;
      if (current === version.current) wait(false);
    }
  }
  const cache = report?.cache;
  return (
    <>
      <button
        aria-haspopup="dialog"
        onClick={() => {
          dialog.current?.showModal();
          void refresh();
        }}
      >
        運用
      </button>
      {createPortal(
        <dialog className="operations" ref={dialog} aria-labelledby="ops-title">
          <div className="ops-actions">
            <h2 id="ops-title">プロジェクトの運用</h2>
            <button disabled={pending} onClick={refresh}>
              更新
            </button>
            <button onClick={() => dialog.current?.close()}>閉じる</button>
          </div>
          {pending && <p role="status">処理中…</p>}
          {error && <p role="alert">{error}</p>}
          {report && cache && !pending && (
            <>
              <h3>解析キャッシュ</h3>
              <dl>
                <div>
                  <dt>リポジトリ</dt>
                  <dd>{cache.graphs} 件</dd>
                  <dd>
                    {size(cache.bytes)} / {size(cache.limit_bytes)}
                  </dd>
                </div>
                <div>
                  <dt>ファイル解析</dt>
                  <dd>{cache.files} 件</dd>
                  <dd>
                    構文 {size(cache.syntax_bytes)} /{" "}
                    {size(cache.syntax_limit_bytes)}
                  </dd>
                </div>
                <div>
                  <dt>AWS 一覧</dt>
                  <dd>{cache.inventories} 件</dd>
                </div>
              </dl>
              <p>
                このプロジェクトで再利用する一時データです。削除しても解析履歴、設定、図の編集内容、実行ログは残ります。
              </p>
              {cleared && <p role="status">キャッシュを削除しました。</p>}
              {confirm ? (
                <div className="ops-actions">
                  <p>
                    キャッシュを削除しますか？ 次回の AWS
                    照合時は一覧を再取得します。
                  </p>
                  <button onClick={() => ask(false)}>キャンセル</button>
                  <button disabled={busy} onClick={clear}>
                    削除する
                  </button>
                </div>
              ) : (
                <button
                  disabled={
                    busy ||
                    (!cache.graphs && !cache.files && !cache.inventories)
                  }
                  onClick={() => ask(true)}
                >
                  キャッシュを削除
                </button>
              )}
              <Log report={report} />
            </>
          )}
        </dialog>,
        document.body,
      )}
    </>
  );
}
