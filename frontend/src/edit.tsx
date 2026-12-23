import { useState, useEffect, useRef } from "react";
import type { Layout } from "./layout";
import type { Graph, Link } from "./main";
type Pos = { x: number; y: number };
import { restore, serialize } from "./editsFile";
export type Edit = {
  pins: Record<string, Pos>;
  levels?: Record<string, Record<string, Pos>>;
  hidden: string[];
  muted: string[];
  added: Link[];
  external?: Record<string, string>;
  groups?: { id: string; name: string; members: string[]; closed: boolean }[];
};
const clear: Edit = {
  levels: {},
  pins: {},
  hidden: [],
  muted: [],
  added: [],
  external: {},
  groups: [],
};
const keyOf = (x: Link) => JSON.stringify([x.a, x.b, x.label]);
export function useEdits(scope: string, depth = "4", embedded?: Edit | null) {
  const memory = useRef(new Map<string, Edit>());
  const [steps, store] = useState<Edit[]>([embedded || clear]);
  const [index, go] = useState(0);
  const [error, warn] = useState(false);
  const [fileError, report] = useState(false);
  useEffect(() => {
    if (embedded !== undefined) {
      store([memory.current.get(scope) || embedded || clear]);
      go(0);
      return;
    }
    let next = clear;
    try {
      const data = localStorage.getItem(scope);
      if (data) next = JSON.parse(data);
    } catch {
      warn(true);
    }
    store([next]);
    go(0);
  }, [scope, embedded]);
  const data = steps[index];
  const activePins = depth === "4" ? data.pins : data.levels?.[depth] || {};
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
    try {
      localStorage.setItem(scope, JSON.stringify(x));
      warn(false);
    } catch {
      warn(true);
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
  function apply(g: Graph, lines: Link[]) {
    const hidden = new Set(data.hidden);
    const muted = new Set(data.muted);
    const nodes = Object.fromEntries(
      Object.entries(g.nodes).filter(([id]) => !hidden.has(id)),
    );
    for (const [id, name] of Object.entries(data.external || {})) {
      if (!hidden.has(id))
        nodes[id] = {
          id,
          logical_id: name,
          type: "External::Manual::System",
          source: { template: "手動追加" },
        };
    }
    const mapped = new Map<string, string>();
    for (const group of groups) {
      const members = group.members.filter((id) => nodes[id]);
      if (group.closed && members.length) {
        for (const id of members) {
          mapped.set(id, group.id);
          delete nodes[id];
        }
        if (!hidden.has(group.id))
          nodes[group.id] = {
            id: group.id,
            logical_id: group.name + " (" + members.length + ")",
            type: "Manual::Group::Group",
            source: { template: "手動グループ" },
          };
      } else
        for (const id of members)
          nodes[id] = { ...nodes[id], manualGroup: group.name };
    }
    const result = [...lines, ...data.added]
      .map((x) => ({
        ...x,
        a: mapped.get(x.a) || x.a,
        b: mapped.get(x.b) || x.b,
      }))
      .filter(
        (x) => x.a !== x.b && nodes[x.a] && nodes[x.b] && !muted.has(keyOf(x)),
      );
    return { nodes, lines: result };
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
          {error && <p role="alert">ブラウザーに保存できません。</p>}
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
                      ...data.added.filter((y) => keyOf(y) !== keyOf(x)),
                      x,
                    ],
                    muted: data.muted.filter((k) => k !== keyOf(x)),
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
                    onClick={() => update({ muted: [...data.muted, keyOf(x)] })}
                  >
                    {x.label} ・ {g.nodes[x.a === id ? x.b : x.a]?.logical_id}{" "}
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
    apply,
    data,
    tools,
    pins: activePins,
    pin: (id: string, p: Pos) => savePins({ ...activePins, [id]: p }),
  };
}
export function position(
  base: Layout | undefined,
  lines: Link[],
  pins: Record<string, Pos>,
) {
  if (!base) return;
  const pos = { ...base.pos };
  for (const [id, p] of Object.entries(pins)) {
    const orig = base.pos[id];
    if (!orig) continue;
    const frame = base.frames
      .filter(
        (f) =>
          orig.x >= f.x &&
          orig.y >= f.y &&
          orig.x + 200 <= f.x + f.w &&
          orig.y + 86 <= f.y + f.h,
      )
      .at(-1);
    const x = Math.min(
      Math.max(frame?.x || 0, p.x),
      (frame ? frame.x + frame.w : base.w) - 200,
    );
    const y = Math.min(
      Math.max(frame ? frame.y + 28 : 0, p.y),
      (frame ? frame.y + frame.h : base.h) - 86,
    );
    if (
      !Object.entries(pos).some(
        ([k, v]) =>
          k !== id && Math.abs(v.x - x) < 200 && Math.abs(v.y - y) < 86,
      )
    )
      pos[id] = { x, y };
  }
  const paths = base.paths.map((path, i) => {
    const link = lines[i];
    if (!link) return path;
    const a = pos[link.a],
      b = pos[link.b];
    if (!a || !b || (a === base.pos[link.a] && b === base.pos[link.b]))
      return path;
    if (Math.abs(a.x - b.x) >= 200) {
      const x = a.x + (a.x < b.x ? 200 : 0),
        z = b.x + (a.x < b.x ? 0 : 200);
      return [
        { x, y: a.y + 43 },
        { x: (x + z) / 2, y: a.y + 43 },
        { x: (x + z) / 2, y: b.y + 43 },
        { x: z, y: b.y + 43 },
      ];
    }
    const y = a.y + (a.y < b.y ? 86 : 0),
      z = b.y + (a.y < b.y ? 0 : 86);
    return [
      { x: a.x + 100, y },
      { x: a.x + 100, y: (y + z) / 2 },
      { x: b.x + 100, y: (y + z) / 2 },
      { x: b.x + 100, y: z },
    ];
  });
  return { ...base, pos, paths };
}
