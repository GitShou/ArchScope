import { NamedDiagrams, withRoles, type Notes } from "./NamedDiagrams";
import { DiagramSharing, type Submission } from "./DiagramSharing";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { clear, selectCards, type Edit } from "./editModel";
import { request } from "./settings";
import type { ViewOptions } from "./viewModel";
import type { Graph } from "./model";
import type { DiagramOp } from "./diagramProposal";
import { previewOperations, sceneFor, type Scene } from "./diagramScene";
import "./diagramWorkspace.css";

type Props = {
  mcp: boolean;
  graph: Graph;
  options: ViewOptions;
  instances: boolean;
  initial: string[];
  run: number;
  ready: boolean;
  render: (
    scene: Scene,
    ids: string[],
    choose: (id: string, extend: boolean) => void,
  ) => ReactNode;
};

export type DiagramVersion = Notes & {
  view_key: string;
  run_id: number;
  diagram: string;
  revision: number;
  latest_run: number;
  mode: number;
  repository: string;
  instances: boolean;
  context: string;
  edit: Edit | null;
  can_restore: boolean;
};

type Result = Awaited<ReturnType<typeof previewOperations>> & {
  targets: string[];
  baseline: Scene;
};
type Change = { op: DiagramOp; checked: boolean };
const kinds = {
  move: "移動",
  pin: "固定",
  unpin: "固定解除",
  align: "整列",
  distribute: "均等配置",
  group: "グループ化",
  collapse: "折りたたみ",
  expand: "展開",
};
function describe(op: DiagramOp) {
  if (op.kind === "move") return "移動 (" + op.dx + ", " + op.dy + ")";
  if ("axis" in op) return kinds[op.kind] + " " + op.axis.toUpperCase();
  return kinds[op.kind] + (op.kind === "group" ? " " + op.name : "");
}

export function DiagramWorkspace(props: Props) {
  const [open, show] = useState(false);
  return (
    <>
      <button disabled={!props.ready} onClick={() => show(true)}>
        図を調整
      </button>
      {open && <Workspace {...props} close={() => show(false)} />}
    </>
  );
}

function Workspace({
  mcp,
  graph,
  options,
  instances,
  run,
  ready,
  render,
  initial,
  close,
}: Props & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [saved, load] = useState<DiagramVersion>();
  const [baseline, setBaseline] = useState<Scene>();
  const [selection, select] = useState(initial);
  const [changes, update] = useState<Change[]>([]);
  const [preview, setPreview] = useState<Result>();
  const [error, warn] = useState("");
  const [notice, inform] = useState("");
  const [sharing, lock] = useState(false);
  const [agent, fromAgent] = useState<Submission>();
  const [pending, wait] = useState(false);
  const [refresh, reload] = useState(0);
  const [folded, fold] = useState(false);
  const [name, rename] = useState("");
  const [original, compare] = useState(false);
  const [diagram, switchTo] = useState("work");
  const [copyPreview, showCopy] = useState<Scene>();
  function open(id: string) {
    setBaseline(undefined);
    load(undefined);
    showCopy(undefined);
    reset();
    select([]);
    switchTo(id);
    reload((n) => n + 1);
  }
  const mode = options.mode;
  const repository = options.repository;
  const endpoint = "diagrams/" + run;
  const query = new URLSearchParams({
    mode: String(mode),
    repository,
    instances: String(instances),
    diagram,
  }).toString();
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    let active = true;
    load(undefined);
    update([]);
    setPreview(undefined);
    setBaseline(undefined);
    warn("");
    request<DiagramVersion>(endpoint + "?" + query)
      .then((v) => {
        if (active) load(v);
      })
      .catch((e) => {
        if (active) warn(String(e));
      });
    return () => {
      active = false;
    };
  }, [endpoint, query, refresh]);
  useEffect(() => {
    if (!saved) return;
    let active = true;
    setBaseline(undefined);
    setPreview(undefined);
    sceneFor(graph, options, saved.edit ?? clear)
      .then((s) => {
        if (active) {
          setBaseline(s);
          select((ids) => ids.filter((id) => Object.hasOwn(s.layout.pos, id)));
        }
      })
      .catch((e) => {
        if (active) warn(String(e));
      });
    return () => {
      active = false;
    };
  }, [graph, options, saved]);
  const operations = useMemo(
    () => changes.filter((c) => c.checked).map((c) => c.op),
    [changes],
  );
  const targets = useMemo(
    () => [...new Set([...selection, ...operations.flatMap((op) => op.ids)])],
    [selection, operations],
  );
  useEffect(() => {
    setPreview(undefined);
    if (!baseline) return;
    let active = true;
    if (!operations.length) return;
    warn("");
    previewOperations(graph, options, baseline, targets, operations)
      .then((value) => {
        if (active) setPreview({ ...value, targets, baseline });
      })
      .catch((e) => {
        if (active) warn(String(e));
      });
    return () => {
      active = false;
    };
  }, [graph, options, baseline, targets, operations]);

  const current =
    preview?.operations === operations &&
    preview.targets === targets &&
    preview.baseline === baseline
      ? preview
      : undefined;
  const scene = !original && current ? current.scene : baseline;
  const canEdit = !copyPreview && !!baseline && ready && !pending && !!saved;
  function reset(next: Change[] = []) {
    warn("");
    inform("");
    compare(false);
    update(next);
    setPreview(undefined);
  }
  function add(op: DiagramOp) {
    if (!canEdit || !selection.length) return;
    reset([...changes, { op, checked: true }]);
  }
  function choose(id: string, extend: boolean) {
    if (
      !pending &&
      !copyPreview &&
      !sharing &&
      baseline &&
      Object.hasOwn(baseline.layout.pos, id)
    )
      select((ids) => selectCards(ids, id, extend));
  }
  async function save(action: "apply" | "restore") {
    if (!saved || !canEdit || (action === "apply" && !current)) return;
    const action_id = crypto.randomUUID();
    const body = {
      version: 1,
      grant: agent,
      view_key: saved.view_key,
      mode,
      repository,
      instances,
      diagram,
      revision: saved.revision,
      context: saved.context,
      action_id,
      action,
      ...(action === "apply" && current
        ? {
            edit: current.scene.edit,
            intent: {
              level: options.depth,
              targets,
              operations,
              origin: agent ? "mcp" : "manual",
            },
          }
        : {}),
    };
    wait(true);
    warn("");
    try {
      let result: DiagramVersion;
      try {
        result = await request<DiagramVersion>(endpoint, "PUT", body);
      } catch (reason) {
        // A dropped response must not trigger a second mutation.
        try {
          result = await request<DiagramVersion>(
            "diagram-actions/" + action_id,
          );
        } catch {
          throw reason;
        }
      }
      fromAgent(undefined);
      reset();
      setBaseline(undefined);
      load(result);
      inform(
        action === "apply" ? "まとめて保存しました。" : "適用前に戻しました。",
      );
    } catch (e) {
      warn(String(e) + " 保存状況を再読込して確認してください。");
    } finally {
      wait(false);
    }
  }
  const ids = selection;
  const selectedGroup = scene?.edit.groups?.find((g) =>
    g.closed
      ? ids.length === 1 && ids[0] === g.id
      : ids.length === g.members.length &&
        g.members.every((id) => ids.includes(id)),
  );
  const duplicateNames = useMemo(() => {
    const seen = new Set<string>();
    const duplicates = new Set<string>();
    for (const n of Object.values(graph.nodes)) {
      if (seen.has(n.logical_id)) duplicates.add(n.logical_id);
      seen.add(n.logical_id);
    }
    return duplicates;
  }, [graph.nodes]);
  const label = (id: string) => {
    const n =
      baseline?.graph.nodes[id] ?? scene?.graph.nodes[id] ?? graph.nodes[id];
    if (!n) return id;
    return duplicateNames.has(n.logical_id)
      ? n.logical_id + " (" + id + ")"
      : n.logical_id;
  };
  const displayed =
    copyPreview ?? (scene ? withRoles(scene, saved?.roles ?? {}) : undefined);
  const delta = current?.delta;
  return (
    <dialog
      aria-label="図の調整"
      ref={dialog}
      className="diagram-workspace"
      onCancel={(e) => {
        e.preventDefault();
        if (!pending) close();
      }}
    >
      <header>
        <strong>図の調整</strong>
        <span>
          解析 #{run} ・ Lv.{options.depth} ・ {saved?.name || "作業用コピー"}{" "}
          {saved && "v" + saved.revision}
        </span>
        <button
          disabled={pending || sharing || !!copyPreview}
          onClick={() => {
            inform("");
            reload((v) => v + 1);
          }}
        >
          再読込
        </button>
        <button disabled={pending} onClick={close}>
          閉じる
        </button>
      </header>
      <div className="workspace-grid">
        <div className="workspace-canvas">
          {displayed ? (
            render(displayed, selection, choose)
          ) : (
            <p>
              {error
                ? "ほかの図を選ぶか、表示条件を変更してください。"
                : "配置を準備しています"}
            </p>
          )}
        </div>
        <section aria-label="調整の内容">
          {error && <p role="alert">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          <p>
            既定の図は維持されます。カードをクリックして選択し、Shift
            を押しながら追加できます。グループ化で周囲の再配置が必要な場合は、操作を追加してから対象を選択に加えてください。
          </p>
          {saved && (
            <NamedDiagrams
              key={saved.context}
              version={saved}
              scene={baseline}
              selection={selection}
              graph={graph}
              options={options}
              disabled={pending || !ready || sharing || !!changes.length}
              label={label}
              busy={wait}
              open={open}
              report={warn}
              describeOp={describe}
              show={showCopy}
            />
          )}
          <strong>選択中 {ids.length} 件</strong>
          <div className="workspace-actions">
            <button
              disabled={sharing || !canEdit}
              onClick={() =>
                baseline &&
                select(
                  Object.keys(baseline.layout.pos).filter(
                    (id) =>
                      !baseline.graph.nodes[id]?.type.startsWith("Summary::"),
                  ),
                )
              }
            >
              全選択
            </button>
            <button disabled={sharing || !canEdit} onClick={() => select([])}>
              全解除
            </button>
          </div>
          <details>
            <summary>選択したカード</summary>
            {ids.map((id) => (
              <div key={id}>{label(id)}</div>
            ))}
          </details>
          {!copyPreview &&
            mcp &&
            options.depth === 2 &&
            mode === 0 &&
            saved &&
            baseline &&
            baseline.depth === 2 && (
              <DiagramSharing
                key={saved.context}
                before={baseline}
                graph={graph}
                options={options}
                version={saved}
                ids={ids}
                receive={(ops, grant) => {
                  fromAgent(grant);
                  if (grant) reset(ops.map((op) => ({ op, checked: true })));
                  else {
                    update([]);
                    setPreview(undefined);
                    compare(false);
                  }
                }}
                submitted={!!agent}
                hasDraft={!!changes.length}
                discarding={wait}
                locked={lock}
                busy={pending || !canEdit}
              />
            )}
          <fieldset
            disabled={
              sharing || !canEdit || !ids.length || changes.length >= 32
            }
          >
            <legend>配置とグループ</legend>
            <div className="workspace-actions">
              {(
                [
                  [-40, 0, "左"],
                  [0, -40, "上"],
                  [0, 40, "下"],
                  [40, 0, "右"],
                ] as const
              ).map(([dx, dy, dir]) => (
                <button
                  key={dir}
                  onClick={() => add({ kind: "move", ids, dx, dy })}
                >
                  {dir}へ
                </button>
              ))}
              <button onClick={() => add({ kind: "pin", ids })}>固定</button>
              <button onClick={() => add({ kind: "unpin", ids })}>
                固定解除
              </button>
              {(["x", "y"] as const).map((axis) => (
                <button
                  key={axis}
                  disabled={ids.length < 2}
                  onClick={() => add({ kind: "align", ids, axis })}
                >
                  {axis === "x" ? "縦" : "横"}に整列
                </button>
              ))}
              {(["x", "y"] as const).map((axis) => (
                <button
                  key={axis}
                  disabled={ids.length < 3}
                  onClick={() => add({ kind: "distribute", ids, axis })}
                >
                  {axis === "x" ? "横" : "縦"}に均等配置
                </button>
              ))}
              <input
                aria-label="新しいグループ名"
                placeholder="グループ名"
                maxLength={40}
                value={name}
                onChange={(e) => rename(e.target.value)}
              />
              <label>
                <input
                  type="checkbox"
                  checked={folded}
                  onChange={(e) => fold(e.target.checked)}
                />
                作成時に折りたたむ
              </label>
              <button
                disabled={ids.length < 2 || !name.trim()}
                onClick={() =>
                  add({
                    kind: "group",
                    ids,
                    id: "group-" + crypto.randomUUID(),
                    name: name.trim(),
                    closed: folded,
                  })
                }
              >
                グループ化
              </button>
              <button
                disabled={!selectedGroup}
                onClick={() =>
                  selectedGroup &&
                  add({
                    kind: selectedGroup.closed ? "expand" : "collapse",
                    ids,
                    id: selectedGroup.id,
                  })
                }
              >
                {selectedGroup?.closed ? "展開" : "折りたたむ"}
              </button>
            </div>
          </fieldset>
          {changes.length > 0 && (
            <fieldset disabled={pending}>
              <legend>採用する操作</legend>
              {changes.map(({ op, checked }, i) => (
                <label key={i}>
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() =>
                      reset(
                        changes.map((item, j) =>
                          i === j ? { op, checked: !checked } : item,
                        ),
                      )
                    }
                  />
                  {describe(op)}　{op.ids.map(label).join("、")}
                </label>
              ))}
            </fieldset>
          )}
          {scene && (
            <p>
              カード {scene.metrics.cards} ・ 線 {scene.metrics.links} ・ 重なり{" "}
              {scene.metrics.overlaps} ・ 交差{" "}
              {scene.metrics.crossings ?? "計測外"}
            </p>
          )}
          {delta && (
            <div className="workspace-impact">
              <button onClick={() => compare(!original)}>
                {original ? "調整後を表示" : "調整前を表示"}
              </button>
              <p>
                移動 {delta.moved.length} ・ 非表示 {delta.hidden.length} ・
                再表示 {delta.shown.length}
              </p>
              <details>
                <summary>移動・固定と接続の変更</summary>
                <div>移動　{delta.moved.map(label).join("、") || "なし"}</div>
                <div>固定　{delta.fixed.map(label).join("、") || "なし"}</div>
                <div>
                  固定解除　{delta.released.map(label).join("、") || "なし"}
                </div>
                <div>再表示　{delta.shown.map(label).join("、") || "なし"}</div>
                <div>グループ　{delta.groups.join("、") || "なし"}</div>
                {[...delta.redirected, ...delta.added].map((l, i) => (
                  <div key={i}>
                    {i < delta.redirected.length ? "集約" : "再表示"}　
                    {label(l.a)} → {label(l.b)} {l.label}
                  </div>
                ))}
              </details>
              <p>
                グループ変更 {delta.groups.length} ・{" "}
                {delta.otherLevels
                  ? "他の詳細度にも影響します"
                  : "この詳細度のみ"}
              </p>
              <details>
                <summary>
                  隠れるカードと元の接続 (
                  {delta.hidden.length + delta.lost.length})
                </summary>
                {delta.hidden.map((id) => (
                  <div key={id}>{label(id)}</div>
                ))}
                {delta.lost.map((l, i) => (
                  <div key={i}>
                    {label(l.a)} → {label(l.b)} {l.label}
                  </div>
                ))}
              </details>
            </div>
          )}
          <div className="workspace-actions">
            <button
              className="primary"
              disabled={!canEdit || !current || original}
              onClick={() => save("apply")}
            >
              まとめて保存
            </button>
            <button
              disabled={sharing || pending || !changes.length}
              onClick={() => reset()}
            >
              案を破棄
            </button>
            <button
              disabled={
                sharing || !canEdit || !!changes.length || !saved?.can_restore
              }
              onClick={() => save("restore")}
            >
              適用前に戻す
            </button>
          </div>
        </section>
      </div>
    </dialog>
  );
}
