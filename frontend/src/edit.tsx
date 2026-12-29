import { useEffect, useRef, useState } from "react";
import type { Graph, Link } from "./model";
import { restore, serialize } from "./editsFile";
import { useEditSession } from "./editSession";
import {
  clear,
  groupCards,
  hideCards,
  legacyKey,
  linkKey,
  muteKeys,
  type Edit,
  type Pos,
} from "./editModel";

function downloadEdits(data: Edit) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob([serialize(data)], { type: "application/json" }),
  );
  a.download = "archscope-edits.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function useEdits(
  scope: string,
  depth = "4",
  embedded?: Edit | null,
  server = false,
) {
  const session = useEditSession(scope, embedded, server);
  const { data, update, move, ready, state } = session;
  const [fileError, report] = useState(false);
  const fileRequest = useRef(0);
  useEffect(() => {
    report(false);
    return () => {
      fileRequest.current++;
    };
  }, [scope, data, ready]);
  const activePins =
    depth === "4" ? data.pins : data.levels?.[depth] || clear.pins;
  function savePins(pins: Record<string, Pos>) {
    update(
      depth === "4" ? { pins } : { levels: { ...data.levels, [depth]: pins } },
    );
  }
  const groups = data.groups || [];
  const failed =
    state === "read_only" ||
    state === "write_failed" ||
    state === "load_failed" ||
    state === "legacy_failed";
  const status = (failed || session.failedElsewhere) && (
    <div className="edit-warning" role="alert">
      {session.failedElsewhere && (
        <p>
          別の図に未保存の変更があります。元の図に戻って編集内容を保存してください。
        </p>
      )}
      {state === "load_failed" &&
        "編集を読み込めません。保存済みの内容を保護するため編集を停止しました。"}
      {state === "read_only" &&
        "このブラウザーの編集を読み込めません。元のデータを保護するため、編集前の図を読み取り専用で表示しています。"}
      {state === "legacy_failed" && (
        <>
          このブラウザーの編集を読み込めません。元のデータはそのまま残り、次の変更からサーバーに保存されます。
          <button onClick={session.skipLegacy}>
            ブラウザーの編集を使わずに開く
          </button>
        </>
      )}
      {state === "write_failed" && (
        <>
          編集を保存できません。別の画面で更新されたか、接続または入力に問題があります。変更をファイルに保存してから読み直してください。
          <button onClick={() => downloadEdits(data)}>
            未保存の編集を保存
          </button>
        </>
      )}
      {failed && <button onClick={session.retry}>編集を再読み込み</button>}
    </div>
  );
  function tools(g: Graph, lines: Link[], ids: string[], deselect: () => void) {
    const [id] = ids;
    const n = g.nodes[id];
    const multi = ids.length > 1;
    const canGroup =
      multi &&
      ids.every(
        (key) => !g.nodes[key].manualGroup && !key.startsWith("group-"),
      );
    function makeGroup(form: HTMLFormElement, members: string[]) {
      const name = String(new FormData(form).get("title") || "").trim();
      const next = groupCards(
        data,
        members,
        name,
        "group-" + crypto.randomUUID(),
      );
      if (!next) {
        const title = form.elements.namedItem("title") as HTMLInputElement;
        title.setCustomValidity(
          "未使用のグループ名と未所属の項目を2件以上指定してください。",
        );
        title.reportValidity();
        title.setCustomValidity("");
        return;
      }
      update({ groups: next });
      form.reset();
    }
    function unpin() {
      const pins = { ...activePins };
      for (const key of ids) delete pins[key];
      savePins(pins);
    }
    function hide() {
      update({ hidden: hideCards(data, ids) });
      deselect();
    }
    if (!ready) return null;
    return (
      <details className="edits" key={scope}>
        <summary>
          <span>図を編集</span>
          {multi && <strong> ・ {ids.length} 件選択</strong>}
        </summary>
        <section>
          <p>
            Ctrl または Shift
            を押しながらクリックすると複数選択できます。選択したカードをドラッグするとまとめて移動します。
          </p>
          <p>
            {embedded !== undefined
              ? "変更は元のHTMLに保存されません。編集内容の移行から配置を保存できます。"
              : server
                ? "変更はこのプロジェクトの図に自動保存されます。"
                : "ドラッグで位置を固定します。変更はこのブラウザーの図に保存されます。"}
          </p>
          {session.legacy && (
            <p>
              このブラウザーの編集を表示しています。次の変更からサーバーに保存します。
            </p>
          )}
          {state === "saving" && <p role="status">編集を保存中…</p>}
          <button disabled={!session.canUndo} onClick={() => move(-1)}>
            元に戻す
          </button>
          <button disabled={!session.canRedo} onClick={() => move(1)}>
            やり直す
          </button>
          <button onClick={() => update(clear)}>全編集を解除</button>
          {multi && (
            <div className="edit-selection">
              <strong>{ids.length} 件を選択中</strong>
              <button onClick={deselect}>選択を解除</button>
              <p>
                {ids
                  .slice(0, 5)
                  .map((key) => g.nodes[key].logical_id)
                  .join("、")}
                {ids.length > 5 && " ほか"}
              </p>
              <button onClick={hide}>まとめて非表示</button>
              {ids.some((key) => activePins[key]) && (
                <button onClick={unpin}>まとめて固定を解除</button>
              )}
              {canGroup ? (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    makeGroup(e.currentTarget, ids);
                  }}
                >
                  <input
                    required
                    name="title"
                    aria-label="選択した項目のグループ名"
                    maxLength={40}
                    placeholder="未使用のグループ名"
                  />
                  <button>選択をグループ化</button>
                </form>
              ) : (
                <p>未所属の項目だけを選ぶとグループ化できます。</p>
              )}
            </div>
          )}
          <details>
            <summary>編集内容の移行</summary>
            <p>
              内部IDや手動の名称を含みます。同じ構成図で使用してください。読み込むと現在の編集を置き換えます。元に戻す操作が可能です。
            </p>
            <button onClick={() => downloadEdits(data)}>編集を保存</button>
            <label>
              編集を読み込む
              <input
                type="file"
                accept=".json"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (!file) return;
                  const request = ++fileRequest.current;
                  report(false);
                  try {
                    if (file.size > 2000000) throw Error();
                    const raw = await file.text();
                    if (request === fileRequest.current) update(restore(raw));
                  } catch {
                    if (request === fileRequest.current) report(true);
                  }
                }}
              />
            </label>
            {fileError && (
              <p role="alert">
                編集ファイルの形式またはサイズを確認してください。
              </p>
            )}
          </details>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const name = String(
                new FormData(e.currentTarget).get("external") || "",
              ).trim();
              if (name) {
                update({
                  external: {
                    ...data.external,
                    ["manual-" + crypto.randomUUID()]: name,
                  },
                });
                e.currentTarget.reset();
              }
            }}
          >
            <input
              aria-label="外部システム名"
              name="external"
              maxLength={60}
              placeholder="外部システム名"
              required
            />
            <button>外部追加</button>
          </form>
          <details>
            <summary>グループ作成</summary>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                makeGroup(
                  e.currentTarget,
                  new FormData(e.currentTarget).getAll("member").map(String),
                );
              }}
            >
              <input
                name="title"
                maxLength={40}
                placeholder="未使用のグループ名"
                required
              />
              <p>未所属の項目を2件以上選択</p>
              {Object.values(g.nodes)
                .filter((n) => !n.manualGroup && !n.id.startsWith("group-"))
                .map((n) => (
                  <label key={n.id} style={{ display: "block" }}>
                    <input type="checkbox" name="member" value={n.id} />
                    {n.logical_id}
                  </label>
                ))}
              <button>グループ化</button>
            </form>
          </details>
          {groups.map((group) => (
            <div key={group.id}>
              {group.name}
              <button
                onClick={() =>
                  update({
                    groups: groups.map((t) =>
                      t === group ? { ...t, closed: !group.closed } : t,
                    ),
                  })
                }
              >
                {group.closed ? "展開" : "折りたたむ"}
              </button>
              <button
                onClick={() =>
                  update({ groups: groups.filter((t) => t !== group) })
                }
              >
                グループ解除
              </button>
            </div>
          ))}
          {!multi && n?.type.startsWith("External::Manual") && (
            <button
              onClick={() => {
                const external = { ...data.external };
                delete external[id];
                update({
                  external,
                  added: data.added.filter((x) => x.a !== id && x.b !== id),
                  groups: groups.map((t) => ({
                    ...t,
                    members: t.members.filter((m) => m !== id),
                  })),
                });
              }}
            >
              外部システムを削除
            </button>
          )}
          {!multi && n && !n.type.startsWith("Manual::") && (
            <>
              <h3>{n.logical_id}</h3>
              <button onClick={hide}>選択を非表示</button>
              {activePins[id] && <button onClick={unpin}>固定を解除</button>}
              <p>手動接続を追加</p>
              <select
                aria-label="手動接続先"
                value=""
                onChange={(e) => {
                  const x = { a: id, b: e.target.value, label: "手動" };
                  if (!x.b) return;
                  update({
                    added: [
                      ...data.added.filter((y) => linkKey(y) !== linkKey(x)),
                      x,
                    ],
                    muted: data.muted.filter(
                      (k) => k !== linkKey(x) && k !== legacyKey(x),
                    ),
                  });
                }}
              >
                <option value="">接続先を選択</option>
                {Object.values(g.nodes)
                  .filter((t) => t.id !== id && !t.type.startsWith("Manual::"))
                  .map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.logical_id}
                    </option>
                  ))}
              </select>
              {lines
                .filter((x) => x.a === id || x.b === id)
                .map((x, i) => (
                  <button
                    key={i}
                    onClick={() =>
                      update({ muted: [...data.muted, ...muteKeys(x)] })
                    }
                  >
                    {x.label} ・ {g.nodes[x.a === id ? x.b : x.a]?.logical_id}{" "}
                    {(x.src || x.evidence) && (
                      <small>{x.src || x.evidence} </small>
                    )}
                    を非表示
                  </button>
                ))}
            </>
          )}
          <p>
            非表示　{data.hidden.length} 件・接続 {data.muted.length} 件
          </p>
          <button onClick={() => update({ muted: [], hidden: [] })}>
            非表示をすべて解除
          </button>
        </section>
      </details>
    );
  }
  return {
    status,
    available: session.available,
    synced: ready && state !== "saving" && !session.failedElsewhere,
    loading: session.loading,
    ready,
    read: session.read,
    prepare: session.prepare,
    data,
    tools,
    pins: activePins,
    pin: (pins: Record<string, Pos>) => savePins({ ...activePins, ...pins }),
  };
}
