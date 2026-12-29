import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { connectedView, withinHops } from "./connected";
import { connectionLayout, visibleDistances } from "./connectionLayout";
import { resourceName, type ResourceSort } from "./resourceSort";
import type { Graph, Link } from "./model";
import type { Layout } from "./layout";
import { selectCards, type Edit } from "./editModel";
import { applyVisibility } from "./viewModel";
import { filterCount, noFilter } from "./resourceFilter";
import { DiagramVisibility, ResourceIcon } from "./ResourceList";
import { HiddenCards } from "./HiddenCards";

export type ConnectionView = {
  root: string;
  limit: number | "all";
  focus: "root" | { id: string } | null;
};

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
    connection: ConnectionView,
  ) => ReactNode;
};

function matchesSearch(node: Graph["nodes"][string], term: string) {
  return [resourceName(node), node.logical_id, node.type, node.repository].some(
    (value) => value?.toLowerCase().includes(term),
  );
}

// Scrolling the entire dialog would also move the diagram on short screens.
function revealRow(row: HTMLElement, container: HTMLElement) {
  const bounds = row.getBoundingClientRect();
  const top = container.getBoundingClientRect().top + container.clientTop;
  const bottom = top + container.clientHeight;
  if (bounds.top < top || bounds.height > container.clientHeight)
    container.scrollTop += bounds.top - top;
  else if (bounds.bottom > bottom)
    container.scrollTop += bounds.bottom - bottom;
}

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
  root: initialRoot,
  edit,
  sharedLinks,
  sort,
  render,
  dismiss,
}: Props & { dismiss: () => void }) {
  const modal = useRef<HTMLDialogElement>(null);
  // Each dialog starts with its own range and no hidden cards.
  const [limit, setLimit] = useState<number | "all">(2);
  const [origin, setOrigin] = useState(initialRoot);
  const [choices, select] = useState([initialRoot]);
  // A refreshed analysis can remove the active resource while the dialog is open.
  const root =
    Object.hasOwn(graph.nodes, origin) ||
    (!sharedLinks && Object.hasOwn(edit.external ?? {}, origin))
      ? origin
      : initialRoot;
  const [hide, setHide] = useState(noFilter);
  const [focus, setFocus] = useState<ConnectionView["focus"]>("root");
  function changeVisibility(next: typeof noFilter) {
    // Reflow after visibility changes still starts at full extent.
    setFocus(null);
    setHide(next);
  }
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
    let direct = 0;
    for (const hops of distance.values()) if (hops === 1) direct++;
    return {
      graph: { ...graph, nodes },
      lines,
      distance,
      direct,
    };
  }, [graph, component, limit]);
  useEffect(() => {
    modal.current?.showModal();
  }, []);
  const shown = useMemo(
    () => applyVisibility(view.graph, view.lines, hide),
    [view, hide],
  );
  // Repack the visible cards, retaining the original hop counts even when
  // the root or an intermediate resource is hidden. Search only affects the list.
  const { entries, layout } = useMemo(() => {
    const distance = shown.beforeHide
      ? visibleDistances(view.distance, shown.subset.nodes)
      : view.distance;
    return {
      entries: Array.from(distance, ([id, hops]) => ({
        node: shown.subset.nodes[id],
        hops,
      })),
      layout: connectionLayout(distance, shown.lines),
    };
  }, [shown, view.distance]);
  const selected = useMemo(() => {
    // A pending AI decision may remove the selection from the connected component.
    // A temporary hide only masks the selection until the card is shown again.
    const ids =
      choices.length && !Object.hasOwn(view.graph.nodes, choices[0])
        ? [root]
        : choices;
    return ids.filter((id) => Object.hasOwn(shown.subset.nodes, id));
  }, [view, choices, root, shown]);
  const [rowRequest, setRowRequest] = useState<{ id: string }>();
  const row = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const item = row.current;
    const list = item?.parentElement;
    if (!item || !list) return;
    revealRow(item, list);
    // At low heights the list itself can be below the controls.
    if (list.parentElement) revealRow(item, list.parentElement);
  }, [rowRequest]);

  function selectFromList(id: string, extend: boolean) {
    const next = selectCards(selected, id, extend);
    select(next);
    // A fresh request also recenters the same row after a manual pan.
    setFocus(next.includes(id) ? { id } : null);
  }
  const diagram = useMemo(
    () =>
      render(
        shown,
        layout,
        selected,
        (id, extend) => {
          const next = selectCards(selected, id, extend);
          setFocus(null);
          select(next);
          if (!next.includes(id)) return;
          // Keep matching searches, but reveal cards outside the results.
          find((query) => {
            const term = query.trim().toLowerCase();
            return !term || matchesSearch(shown.subset.nodes[id], term)
              ? query
              : "";
          });
          setRowRequest({ id });
        },
        { root, limit, focus },
      ),
    [shown, layout, selected, render, root, limit, focus],
  );
  const nextRoot =
    selected.length === 1 && selected[0] !== root ? selected[0] : undefined;
  function changeRoot() {
    if (!nextRoot) return;
    setOrigin(nextRoot);
    setFocus("root");
    select([nextRoot]);
    find("");
  }
  const { direct } = view;
  const term = search.trim().toLowerCase();
  const matches = term
    ? entries.filter(({ node }) => matchesSearch(node, term))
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
        <span aria-live="polite">
          起点 {resourceName(view.graph.nodes[root])} ・ 範囲内{" "}
          {view.distance.size} / 全 {component.distance.size} 件（直接 {direct}{" "}
          件、間接 {view.distance.size - direct - 1} 件）
          <br />
          {sharedLinks ? "共有された範囲内で、" : ""}
          元の図の表示条件を一時的に外し、矢印の向きに関係なく接続をたどります。
        </span>
        <button onClick={() => modal.current?.close()}>元の図に戻る</button>
      </header>
      <div className="resource-tools connection-visibility">
        {filterCount(hide) ? (
          <HiddenCards
            nodes={Object.values(component.nodes)}
            filter={hide}
            change={changeVisibility}
            count={shown.all.length - shown.nodes.length}
          />
        ) : (
          <small>ここでの非表示はこの画面を閉じるまで有効です。</small>
        )}
        <DiagramVisibility
          nodes={shown.all}
          filter={hide}
          change={changeVisibility}
          sort={sort}
        />
      </div>
      <div className="workspace-grid">
        <div className="workspace-canvas">{diagram}</div>
        <section aria-label="接続リソース一覧">
          <div className="connection-list-heading">
            <strong>接続リソース一覧</strong>
            <small>
              {matches.length} / {view.distance.size} 件表示
            </small>
          </div>
          <label className="connection-range">
            <span>表示範囲</span>
            <select
              aria-label="接続の表示範囲"
              value={limit}
              onChange={(e) => {
                setLimit(
                  e.target.value === "all" ? "all" : Number(e.target.value),
                );
                setFocus("root");
              }}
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
          <button
            type="button"
            className={nextRoot ? "primary" : undefined}
            disabled={!nextRoot}
            onClick={changeRoot}
            title={
              nextRoot
                ? "表示範囲と非表示条件を保って接続をたどり直します"
                : "現在の起点以外から1件選択してください"
            }
          >
            このリソースを起点にする
          </button>
          <div className="connection-items" key={root}>
            {matches.map(({ node: n, hops }) => (
              <button
                key={n.id}
                ref={rowRequest?.id === n.id ? row : undefined}
                aria-pressed={selected.includes(n.id)}
                onClick={(e) =>
                  selectFromList(n.id, e.ctrlKey || e.shiftKey || e.metaKey)
                }
              >
                <ResourceIcon type={n.type} />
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
