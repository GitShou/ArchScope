import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { connectedView } from "./connected";
import { connectionLayout } from "./connectionLayout";
import { resourceName } from "./resourceSort";
import type { Graph, Link } from "./model";
import type { Layout } from "./layout";
import type { Edit } from "./editModel";

type Props = {
  graph: Graph;
  root: string;
  edit: Edit;
  sharedLinks?: Link[];
  render: (
    graph: Graph,
    lines: Link[],
    layout: Layout | undefined,
    selected: string,
    select: (id: string) => void,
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
  render,
  dismiss,
}: Props & { dismiss: () => void }) {
  const modal = useRef<HTMLDialogElement>(null);
  const [choice, select] = useState(root);
  const [search, find] = useState("");
  const view = useMemo(() => {
    const { nodes, lines, distance } = connectedView(
      graph,
      root,
      edit,
      sharedLinks,
    );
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
  }, [graph, root, edit, sharedLinks]);
  useEffect(() => {
    modal.current?.showModal();
  }, []);
  // An in-flight review can remove a previously selected inference.
  const selected = Object.hasOwn(view.graph.nodes, choice) ? choice : root;
  const diagram = useMemo(
    () => render(view.graph, view.lines, view.layout, selected, select),
    [view, selected, render],
  );
  const { entries, direct } = view;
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
          起点 {resourceName(view.graph.nodes[root])} ・ 全 {entries.length}{" "}
          件（直接 {direct} 件、間接 {entries.length - direct - 1} 件）
          <br />
          {sharedLinks ? "共有された範囲内で、" : ""}
          元の図の表示条件を一時的に外し、矢印の向きに関係なく接続をたどります。
        </span>
        <button onClick={() => modal.current?.close()}>元の図に戻る</button>
      </header>
      <div className="workspace-grid">
        <div className="workspace-canvas">{diagram}</div>
        <section aria-label="接続リソース一覧">
          <strong>接続リソース一覧</strong>
          <input
            type="search"
            aria-label="接続リソース一覧を検索"
            placeholder="一覧を名前・種類・リポジトリで検索"
            value={search}
            onChange={(e) => find(e.target.value)}
          />
          <small>選択中　{resourceName(view.graph.nodes[selected])}</small>
          <div className="connection-items">
            {matches.map(({ node: n, hops }) => (
              <button
                key={n.id}
                aria-pressed={selected === n.id}
                onClick={() => select(n.id)}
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
            {!matches.length && <p>一致するリソースはありません。</p>}
          </div>
        </section>
      </div>
    </dialog>
  );
}
