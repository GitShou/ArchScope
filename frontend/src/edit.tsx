import { useState, useEffect, useRef } from "react";
import type { Graph, Link } from "./model";
import { openEditStore, restore, serialize } from "./editsFile";
import {
  clear,
  legacyKey,
  linkKey,
  muteKeys,
  type Edit,
  type Pos,
} from "./editModel";
export function useEdits(scope: string, depth = "4", embedded?: Edit | null) {
  const memory = useRef(new Map<string, Edit>());
  const [steps, store] = useState<Edit[]>([embedded || clear]);
  const [index, go] = useState(0);
  const storage = useRef<ReturnType<typeof openEditStore> | null>(null);
  const [error, warn] = useState("");
  const [fileError, report] = useState(false);
  useEffect(() => {
    storage.current = null;
    warn("");
    if (embedded !== undefined) {
      store([memory.current.get(scope) || embedded || clear]);
      go(0);
      return;
    }
    let next = clear;
    try {
      storage.current = openEditStore(scope);
      next = storage.current.data ?? clear;
    } catch {
      warn(
        "保存済みの編集を読み込めません。元のデータを保護するため、変更は保存されません。",
      );
    }
    store([next]);
    go(0);
  }, [scope, embedded]);
  const data = steps[index];
  const activePins =
    depth === "4" ? data.pins : data.levels?.[depth] || clear.pins;
  function savePins(pins: Record<string, Pos>) {
    update(
      depth === "4" ? { pins } : { levels: { ...data.levels, [depth]: pins } },
    );
  }
  function save(x: Edit) {
    if (embedded !== undefined) {
      memory.current.set(scope, x);
      return;
    }
    if (storage.current?.scope !== scope) return;
    try {
      storage.current.save(x);
      warn("");
    } catch {
      warn("ブラウザーに保存できません。");
    }
  }
  function update(change: Partial<Edit>) {
    const next = { ...data, ...change };
    const history = [...steps.slice(0, index + 1), next].slice(-51);
    store(history);
    go(history.length - 1);
    save(next);
  }
  function move(delta: number) {
    go(index + delta);
    save(steps[index + delta]);
  }
  const groups = data.groups || [];
  function read(nextScope: string, initial?: Edit | null) {
    if (nextScope === scope) return data;
    if (initial !== undefined)
      return memory.current.get(nextScope) || initial || clear;
    try {
      return openEditStore(nextScope).data ?? clear;
    } catch {
      return undefined;
    }
  }
  function tools(g: Graph, lines: Link[], id: string) {
    const n = g.nodes[id];
    return (
      <details className="edits">
        <summary>図を編集</summary>
        <section>
          <p>
            {embedded === undefined
              ? "ドラッグで位置を固定します。変更はこのブラウザーの図に保存されます。"
              : "変更は元のHTMLに保存されません。編集内容の移行から配置を保存できます。"}
          </p>
          {error && <p role="alert">{error}</p>}
          <button disabled={!index} onClick={() => move(-1)}>
            元に戻す
          </button>
          <button disabled={index === steps.length - 1} onClick={() => move(1)}>
            やり直す
          </button>
          <button onClick={() => update(clear)}>全編集を解除</button>
          <details>
            <summary>編集内容の移行</summary>
            <p>
              内部IDや手動の名称を含みます。同じ構成図で使用してください。読み込むと現在の編集を置き換えます。元に戻す操作が可能です。
            </p>
            <button
              onClick={() => {
                const a = document.createElement("a");
                a.href = URL.createObjectURL(
                  new Blob([serialize(data)], { type: "application/json" }),
                );
                a.download = "archscope-edits.json";
                a.click();
                setTimeout(() => URL.revokeObjectURL(a.href), 1000);
              }}
            >
              編集を保存
            </button>
            <label>
              編集を読み込む
              <input
                type="file"
                accept=".json"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (!file) return;
                  try {
                    if (file.size > 2000000) throw Error();
                    update(restore(await file.text()));
                    report(false);
                  } catch {
                    report(true);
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
                const form = new FormData(e.currentTarget),
                  name = String(form.get("title") || "").trim(),
                  members = form.getAll("member").map(String);
                if (
                  name &&
                  members.length >= 2 &&
                  !groups.some((g) => g.name === name)
                ) {
                  update({
                    groups: [
                      ...groups,
                      {
                        name,
                        members,
                        id: "group-" + crypto.randomUUID(),
                        closed: false,
                      },
                    ],
                  });
                  e.currentTarget.reset();
                }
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
          {n?.type.startsWith("External::Manual") && (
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
          {n && !n.type.startsWith("Manual::") && (
            <>
              <h3>{n.logical_id}</h3>
              <button onClick={() => update({ hidden: [...data.hidden, id] })}>
                選択を非表示
              </button>
              {activePins[id] && (
                <button
                  onClick={() => {
                    const pins = { ...activePins };
                    delete pins[id];
                    savePins(pins);
                  }}
                >
                  固定を解除
                </button>
              )}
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
    read,
    data,
    tools,
    pins: activePins,
    pin: (id: string, p: Pos) => savePins({ ...activePins, [id]: p }),
  };
}
