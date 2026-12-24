import { useEffect, useState } from "react";
import type { DiagramVersion } from "./DiagramWorkspace";
import { request } from "./settings";
import type { Graph } from "./model";
import { clear } from "./editModel";
import { sceneFor, type Scene } from "./diagramScene";
import type { ViewOptions } from "./viewModel";
import type { DiagramOp } from "./diagramProposal";

type Entry = Pick<DiagramVersion, "run_id" | "diagram" | "revision" | "name">;
type Change = {
  id: string;
  status: string;
  reason: string;
  candidates: string[];
};
type Intent = {
  origin?: "manual" | "mcp";
  level: number;
  operations: DiagramOp[];
};
export type Notes = {
  name: string;
  roles: Record<string, string>;
  intents: Intent[];
  changes: Change[];
};
type Copy = {
  version: 1;
  action_id: string;
  name: string;
  mode: number;
  repository: string;
  instances: boolean;
  view_key: string;
  source: Pick<DiagramVersion, "diagram" | "run_id" | "context" | "revision">;
};
const words: Record<string, string> = {
  added: "追加・未分類",
  changed: "根拠の変更",
  held: "保留",
  renamed: "改名候補",
  removed: "消失",
  split: "分割候補",
  merged: "統合候補",
  partial: "部分解析",
  ambiguous: "複数候補",
  applied: "引き継ぎ済み",
};

function Review({
  changes,
  label,
}: {
  changes: Change[];
  label: (id: string) => string;
}) {
  const [all, expand] = useState(false);
  const pending = changes.filter((item) => item.status !== "applied");
  if (!changes.length) return null;
  return (
    <details open={pending.length > 0}>
      <summary>
        要確認 {pending.length} 件 ・ 引き継ぎ済み{" "}
        {changes.length - pending.length} 件
      </summary>
      <label>
        <input
          type="checkbox"
          checked={all}
          onChange={(e) => expand(e.target.checked)}
        />
        引き継ぎ済みも表示
      </label>
      {(all ? changes : pending).map(
        ({ id, status, reason, candidates }, i) => (
          <p key={i}>
            <strong>{words[status] ?? "確認待ち"}</strong> {label(id)}
            <br />
            {reason}
            {!!candidates.length && (
              <small>　候補　{candidates.map(label).join("、")}</small>
            )}
          </p>
        ),
      )}
    </details>
  );
}

export function withRoles(scene: Scene, roles: Notes["roles"]): Scene {
  if (!Object.keys(roles).length) return scene;
  const nodes = { ...scene.graph.nodes };
  for (const [key, role] of Object.entries(roles)) {
    const node = nodes[key];
    if (node)
      nodes[key] = {
        ...node,
        annotation: { label: role, note: node.annotation?.note ?? "" },
      };
  }
  return { ...scene, graph: { ...scene.graph, nodes } };
}

function conflicts(scene: Scene, level: number) {
  const pins =
    level === 4 ? scene.edit.pins : (scene.edit.levels?.[level] ?? {});
  return Object.entries(pins)
    .filter(([id, pt]) => {
      const actual = scene.layout.pos[id];
      return actual && (pt.x !== actual.x || pt.y !== actual.y);
    })
    .map(([id]) => id);
}

type Props = {
  version: DiagramVersion;
  selection: string[];
  disabled: boolean;
  scene?: Scene;
  describeOp: (op: DiagramOp) => string;
  graph: Graph;
  options: ViewOptions;
  label: (id: string) => string;
  busy: (value: boolean) => void;
  open: (id: string) => void;
  report: (text: string) => void;
  show: (preview: Scene | undefined) => void;
};

export function NamedDiagrams({
  version,
  selection,
  disabled,
  scene,
  describeOp,
  graph,
  options,
  label,
  busy,
  open,
  report,
  show,
}: Props) {
  const [list, setList] = useState<Entry[]>([]);
  const [source, setSource] = useState("");
  const [title, rename] = useState("");
  const [role, describe] = useState("");
  const [draft, setDraft] = useState<{
    copy: Copy;
    data: DiagramVersion & { target_context: string };
    conflicts: string[];
  }>();
  const [ack, confirm] = useState(false);
  const { run_id, diagram, mode, repository, instances, view_key, roles } =
    version;
  const base = "diagrams/" + run_id;
  const query = new URLSearchParams({
    mode: String(mode),
    repository,
    instances: String(instances),
  }).toString();
  const historical = list.filter((d) => d.run_id < run_id);
  const item = historical.find((d) => d.run_id + "/" + d.diagram === source);
  const single = scene && selection.length === 1 ? selection[0] : "";
  const overlap = scene ? conflicts(scene, options.depth) : [];
  useEffect(() => {
    let live = true;
    request<{ diagrams: Entry[] }>(base + "/list?" + query)
      .then((r) => {
        if (live) setList(r.diagrams);
      })
      .catch((e) => {
        if (live) report(String(e));
      });
    return () => {
      live = false;
    };
  }, [base, query, report]);
  useEffect(() => {
    describe(roles[single] ?? "");
  }, [roles, single]);

  async function execute(
    payload: object,
    method: "PUT" | "POST",
    action_id: string,
  ) {
    let result: DiagramVersion;
    try {
      result = await request<DiagramVersion>(base, method, payload);
    } catch (e) {
      try {
        result = await request<DiagramVersion>("diagram-actions/" + action_id);
      } catch {
        throw e;
      }
    }
    show(undefined);
    open(result.diagram);
  }

  async function action(fn: () => Promise<void>) {
    report("");
    busy(true);
    try {
      await fn();
    } catch (e) {
      report(String(e));
    } finally {
      busy(false);
    }
  }

  function editRole() {
    void action(async () => {
      const next = { ...roles };
      if (role.trim()) next[single] = role.trim();
      else delete next[single];
      const action_id = crypto.randomUUID();
      await execute(
        {
          action: "roles",
          version: 1,
          action_id,
          view_key,
          mode,
          repository,
          instances,
          diagram,
          context: version.context,
          revision: version.revision,
          roles: next,
        },
        "PUT",
        action_id,
      );
    });
  }

  function prepare() {
    void action(async () => {
      const src = item
        ? await request<DiagramVersion>(
            "diagrams/" +
              item.run_id +
              "?" +
              query +
              "&diagram=" +
              encodeURIComponent(item.diagram),
          )
        : version;
      const copy: Copy = {
        version: 1,
        action_id: crypto.randomUUID(),
        name: title.trim(),
        mode,
        repository,
        instances,
        view_key,
        source: {
          diagram: src.diagram,
          run_id: src.run_id,
          revision: src.revision,
          context: src.context,
        },
      };
      const data = await request<DiagramVersion & { target_context: string }>(
        base,
        "POST",
        { ...copy, preview: true },
      );
      const preview = await sceneFor(graph, options, data.edit ?? clear);
      const moved: string[] = [];
      // Pins on other levels also need validation when transferring from a filtered view.
      for (const level of [1, 2, 3, 4]) {
        const pins = level === 4 ? data.edit?.pins : data.edit?.levels?.[level];
        if (!pins || !Object.keys(pins).length) continue;
        const prefix = "Lv." + level + " ";
        if (level === options.depth) {
          for (const id of conflicts(preview, level))
            moved.push(prefix + label(id));
        }
        try {
          const full = await sceneFor(
            graph,
            {
              ...options,
              depth: level,
              filter: { query: "", ids: [], types: [] },
            },
            data.edit ?? clear,
          );
          for (const id of conflicts(full, level))
            moved.push(prefix + label(id));
          const unknown = Object.keys(pins).filter(
            (id) => !Object.hasOwn(full.layout.pos, id),
          );
          if (unknown.length)
            moved.push(prefix + "表示外 " + unknown.length + "件");
        } catch {
          moved.push(prefix + "未確認 " + Object.keys(pins).length + "件");
        }
      }
      setDraft({ copy, data, conflicts: [...new Set(moved)] });
      confirm(false);
      show(withRoles(preview, data.roles));
    });
  }

  return (
    <fieldset className="named-diagrams" disabled={disabled}>
      <legend>用途別の図</legend>
      <select
        aria-label="表示する図"
        value={diagram}
        disabled={!!draft}
        onChange={(e) => open(e.target.value)}
      >
        <option value="work">作業用コピー</option>
        {diagram !== "work" &&
          !list.some((d) => d.run_id === run_id && d.diagram === diagram) && (
            <option value={diagram}>{version.name}</option>
          )}
        {list
          .filter((x) => x.run_id === run_id && x.diagram !== "work")
          .map((d) => (
            <option key={d.diagram} value={d.diagram}>
              {d.name}
            </option>
          ))}
      </select>
      {!draft && (
        <>
          {overlap.length > 0 && (
            <p role="alert">
              固定位置の再調整が必要です。{overlap.map(label).join("、")}
            </p>
          )}
          <Review changes={version.changes} label={label} />
          <details>
            <summary>複製・過去の図から引き継ぐ</summary>
            <label>
              複製元
              <select
                aria-label="複製元"
                value={source}
                onChange={(e) => setSource(e.target.value)}
              >
                <option value="">表示中の図</option>
                {historical.map((d) => (
                  <option
                    key={d.run_id + "/" + d.diagram}
                    value={d.run_id + "/" + d.diagram}
                  >
                    解析 #{d.run_id} ・ {d.name}
                  </option>
                ))}
              </select>
            </label>
            <input
              aria-label="新しい図の名前"
              maxLength={60}
              placeholder="例　移行説明"
              value={title}
              onChange={(e) => rename(e.target.value)}
            />
            <button onClick={prepare} disabled={!title.trim()}>
              新しい図を確認
            </button>
          </details>
          <details>
            <summary>役割名と配置の履歴</summary>
            {single ? (
              <>
                <p>元の表示　{label(single)}</p>
                <input
                  value={role}
                  onChange={(e) => describe(e.target.value)}
                  maxLength={60}
                  aria-label="この図での役割名"
                  placeholder="例　旧受注画面"
                />
                <button
                  disabled={role.trim() === (roles[single] ?? "")}
                  onClick={editRole}
                >
                  {role.trim() ? "役割名を保存" : "役割名を解除"}
                </button>
              </>
            ) : (
              <p>役割名を付けるカードを1件選択してください。</p>
            )}
            {Object.entries(roles).map(([id, value]) => (
              <div key={id}>
                利用者の補足　{label(id)} → {value}
              </div>
            ))}
            {version.intents.map((entry, i) => (
              <div key={i}>
                {entry.origin === "mcp" ? "エージェント案を採用" : "手動"}　Lv.
                {entry.level}
                {entry.operations.map((op, j) => (
                  <div key={j}>
                    {describeOp(op)}　{op.ids.map(label).join("、")}
                  </div>
                ))}
              </div>
            ))}
          </details>
        </>
      )}
      {draft && (
        <>
          <strong>確認中　{draft.data.name}</strong>
          <Review changes={draft.data.changes} label={label} />
          {draft.conflicts.length > 0 && (
            <label>
              <input
                type="checkbox"
                checked={ack}
                onChange={(e) => confirm(e.target.checked)}
              />
              固定位置に競合または未確認のカードがあります。作成後に再調整する箇所を確認しました。
              {draft.conflicts.join("、")}
            </label>
          )}
          <div className="workspace-actions">
            <button
              disabled={draft.conflicts.length > 0 && !ack}
              onClick={() =>
                action(async () => {
                  await execute(
                    {
                      ...draft.copy,
                      preview: false,
                      target_context: draft.data.target_context,
                    },
                    "POST",
                    draft.copy.action_id,
                  );
                })
              }
            >
              この内容で作成
            </button>
            <button
              onClick={() => {
                setDraft(undefined);
                show(undefined);
              }}
            >
              作成を取りやめる
            </button>
          </div>
        </>
      )}
    </fieldset>
  );
}
