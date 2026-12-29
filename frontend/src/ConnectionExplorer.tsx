import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { connectedView, withinHops } from "./connected";
import { connectionLayout } from "./connectionLayout";
import { resourceName, type ResourceSort } from "./resourceSort";
import type { Graph, Link } from "./model";
import type { Layout } from "./layout";
import { selectCards, type Edit } from "./editModel";
import { applyVisibility } from "./viewModel";
import { filterCount, noFilter } from "./resourceFilter";
import { DiagramVisibility } from "./ResourceList";
import { HiddenCards, HideSelection } from "./HiddenCards";

type Props = {
  graph: Graph;
  root: string;
  edit: Edit;
  sharedLinks?: Link[];
  sort: ResourceSort;
  render: (
    shown: ReturnType<typeof applyVisibility>,
    layout: Layout | undefined,
    selected: string[],
    select: (id: string, extend: boolean) => void,
  ) => ReactNode;
};

export function ConnectionExplorer(props: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button aria-haspopup="dialog" onClick={() => setOpen(true)}>
        このリソースと接続先に絞る
      </button>
      {open &&
        createPortal(
          <Explorer {...props} dismiss={() => setOpen(false)} />,
          document.body,
        )}
    </>
  );
}

function Explorer({
  graph,
  root,
  edit,
  sharedLinks,
  sort,
  render,
  dismiss,
}: Props & { dismiss: () => void }) {
  const modal = useRef<HTMLDialogElement>(null);
  // Each dialog starts with its own range and no hidden cards.
  const [limit, setLimit] = useState<number | "all">(2);
  const [choices, select] = useState([root]);
  const [hide, setHide] = useState(noFilter);
  const [search, find] = useState("");
  const component = useMemo(
    () => connectedView(graph, root, edit, sharedLinks),
    [graph, root, edit, sharedLinks],
  );
  const ranges = useMemo(() => {
    let max = 2;
    for (const hops of component.distance.values()) max = Math.max(max, hops);
    return Array.from({ length: max }, (_, i) => i + 1);
  }, [component]);
  const view = useMemo(() => {
    const { nodes, lines, distance } = withinHops(component, limit);
    const entries = Array.from(distance, ([id, hops]) => ({
      node: nodes[id],
      hops,
    }));
    return {
      graph: { ...graph, nodes },
      lines,
      entries,
      layout: connectionLayout(distance, lines),
      direct: entries.filter((e) => e.hops === 1).length,
    };
  }, [graph, component, limit]);
  useEffect(() => {
    modal.current?.showModal();
  }, []);
  const shown = useMemo(
    () => applyVisibility(view.graph, view.lines, hide),
    [view, hide],
  );
  const selected = useMemo(() => {
    // A pending AI decision may remove the selection from the connected component.
    // A temporary hide only masks the selection until the card is shown again.
    const ids =
      choices.length && !Object.hasOwn(view.graph.nodes, choices[0])
        ? [root]
        : choices;
    return ids.filter((id) => Object.hasOwn(shown.subset.nodes, id));
  }, [view, choices, root, shown]);
  const diagram = useMemo(
    () =>
      render(shown, view.layout, selected, (id, extend) =>
        select(selectCards(selected, id, extend)),
      ),
    [shown, view, selected, render],
  );
  const { direct } = view;
  const entries = useMemo(
    () =>
      shown.beforeHide
        ? view.entries.filter(({ node }) =>
            Object.hasOwn(shown.subset.nodes, node.id),
          )
        : view.entries,
    [shown, view],
  );
  const term = search.trim().toLowerCase();
  const matches = term
    ? entries.filter(({ node: n }) =>
        [resourceName(n), n.logical_id, n.type, n.repository].some((v) =>
          v?.toLowerCase().includes(term),
        ),
      )
    : entries;
  return (
    <dialog
      className="diagram-workspace connection-explorer"
      aria-label="接続リソース"
      ref={modal}
      onClose={dismiss}
    >
      <header>
        <strong>接続リソース</strong>
        <span>
          起点 {resourceName(view.graph.nodes[root])} ・ 範囲内{" "}
          {view.entries.length} / 全 {component.distance.size} 件（直接 {direct}{" "}
          件、間接 {view.entries.length - direct - 1} 件）
          <br />
          {sharedLinks ? "共有された範囲内で、" : ""}
          元の図の表示条件を一時的に外し、矢印の向きに関係なく接続をたどります。
        </span>
        <button onClick={() => modal.current?.close()}>元の図に戻る</button>
      </header>
      <div className="resource-tools connection-visibility">
        <label className="connection-range">
          <span>表示範囲</span>
          <select
            aria-label="接続の表示範囲"
            value={limit}
            onChange={(e) =>
              setLimit(
                e.target.value === "all" ? "all" : Number(e.target.value),
              )
            }
          >
            {ranges.map((hops) => (
              <option key={hops} value={hops}>
                {hops === 1 ? "1段先まで（直接のみ）" : hops + "段先まで"}
              </option>
            ))}
            {limit !== "all" && limit > ranges.length && (
              <option value={limit}>{limit}段先まで</option>
            )}
            <option value="all">すべて</option>
          </select>
        </label>
        {filterCount(hide) ? (
          <HiddenCards
            nodes={Object.values(component.nodes)}
            filter={hide}
            change={setHide}
            count={shown.all.length - shown.nodes.length}
          />
        ) : (
          <small>ここでの非表示はこの画面を閉じるまで有効です。</small>
        )}
        <DiagramVisibility
          nodes={shown.all}
          filter={hide}
          change={setHide}
          sort={sort}
        />
      </div>
      <div className="workspace-grid">
        <div className="workspace-canvas">{diagram}</div>
        <section aria-label="接続リソース一覧">
          <div className="connection-list-heading">
            <strong>接続リソース一覧</strong>
            <small>
              {matches.length} / {view.entries.length} 件表示
            </small>
          </div>
          <input
            type="search"
            aria-label="接続リソース一覧を検索"
            placeholder="一覧を名前・種類・リポジトリで検索"
            value={search}
            onChange={(e) => find(e.target.value)}
          />
          <small>
            {selected.length
              ? "選択中　" +
                resourceName(view.graph.nodes[selected[0]]) +
                (selected.length > 1
                  ? " ほか " + (selected.length - 1) + " 件"
                  : "")
              : "カードを選択してください"}
          </small>
          <HideSelection ids={selected} filter={hide} change={setHide} />
          <div className="connection-items">
            {matches.map(({ node: n, hops }) => (
              <button
                key={n.id}
                aria-pressed={selected.includes(n.id)}
                onClick={(e) =>
                  select(
                    selectCards(
                      selected,
                      n.id,
                      e.ctrlKey || e.shiftKey || e.metaKey,
                    ),
                  )
                }
              >
                <span>
                  {hops === 0
                    ? "起点"
                    : hops === 1
                      ? "直接"
                      : "間接・" + hops + "段先"}
                </span>
                {resourceName(n)}
                <small>
                  {n.type}
                  {n.repository && " / " + n.repository}
                </small>
              </button>
            ))}
            {!matches.length && (
              <p>
                {entries.length
                  ? "一致するリソースはありません。"
                  : "すべて非表示です。"}
              </p>
            )}
          </div>
        </section>
      </div>
    </dialog>
  );
}
