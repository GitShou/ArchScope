import { listChunks } from "./listChunks";
import { memo, useEffect, useId, useRef, useState } from "react";
import { icon } from "./layout";
import { resourceContext, type StackLabels } from "./stackLabels";
import { icons } from "./icons";
import {
  chooseCandidates,
  filterCount,
  type ChoiceKey,
  matchesResource,
  noFilter,
  toggleChoice,
  typeCounts,
  type Resource,
  type ResourceFilter,
} from "./resourceFilter";
import {
  nextResourceSort,
  sortResources,
  resourceName,
  type ResourceSort,
} from "./resourceSort";
import "./resourceList.css";

const paths = {
  list: "M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1",
  filter: "M3 4h18l-7 8v7l-4 2v-9Z",
  hidden:
    "M3 3l18 18M10 5.2A11 11 0 0 1 22 12a17 17 0 0 1-3 4M6 6.8A17 17 0 0 0 2 12c3 5 8 9 15 6M9.9 9.9a3 3 0 0 0 4.2 4.2",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6",
  cube: "M12 2l9 5v10l-9 5-9-5V7Zm-9 5 9 5 9-5M12 12v10",
  file: "M5 2h9l5 5v15H5ZM14 2v6h5M9 12h6M9 16h6",
  links: "M9 8h6v6H9zM2 17h6v5H2zM16 17h6v5h-6zM9 11H5v6m10-6h4v6M12 8V2",
  close: "M6 6l12 12M6 18 18 6",
  down: "M6 9l6 6 6-6",
  sort: "M7 20V4m-4 4 4-4 4 4M17 4v16m-4-4 4 4 4-4",
  ascending: "M12 20V4m-6 6 6-6 6 6",
  descending: "M12 4v16m-6-6 6 6 6-6",
  shield: "M12 2l9 4v5q0 7-9 11-9-4-9-11V6ZM8 11l3 3 5-5",
  code: "m7 6-6 6 6 6m10-12 6 6-6 6M14 3l-4 18",
};
export function ListIcon({ name }: { name: keyof typeof paths }) {
  return (
    <svg
      className="list-icon"
      width="17"
      height="17"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  );
}

export function ResourceIcon({ type }: { type: string }) {
  const src =
    icon(type) || (Object.hasOwn(icons, type) ? icons[type] : undefined);
  if (/^AWS::EC2::SecurityGroup/.test(type))
    return (
      <i className="resource-symbol security">
        <ListIcon name="shield" />
      </i>
    );
  // A decorative bundled image can skip loading and painting until its chunk
  // is visible, without registering a lazy-loading observer per row.
  return typeof src === "string" ? (
    <i
      className="resource-symbol"
      style={{ content: "url(" + src + ")" }}
      aria-hidden="true"
    />
  ) : (
    <i className="resource-symbol">
      <ListIcon name={type.startsWith("CI::") ? "code" : "cube"} />
    </i>
  );
}

type Props = {
  stackLabels: StackLabels;
  nodes: Resource[];
  filter: ResourceFilter;
  change: (next: ResourceFilter) => void;
};

function ResourceName({
  node,
  stackLabels,
}: {
  node: Resource;
  stackLabels: StackLabels;
}) {
  const context = resourceContext(node, stackLabels);
  return (
    <span className="resource-name" title={context || node.id}>
      {resourceName(node)}
      <small>
        {[context, node.annotation?.label && node.logical_id]
          .filter(Boolean)
          .join(" / ")}
      </small>
    </span>
  );
}

type ChoiceProps = Props & { sort: ResourceSort };
type PickerProps = ChoiceProps & { hide: boolean };

const choiceOrder: ChoiceKey[] = ["types", "ids", "excludedServices"];

function Choices({
  nodes,
  stackLabels,
  filter,
  change,
  sort,
  hide,
  id,
}: PickerProps & { id: string }) {
  const [key, setKey] = useState<ChoiceKey>(choiceOrder[0]);
  const [text, search] = useState("");
  const [limit, show] = useState(100);
  const term = text.trim().toLowerCase();
  const selected = new Set(filter[key]);
  const services = key === "excludedServices";
  const invert = services && !hide;
  const checked = (value: string) => invert !== selected.has(value);
  const choices =
    key !== "ids"
      ? typeCounts(nodes, services, !hide)
          .filter(([type]) => type.toLowerCase().includes(term))
          .map(([type, count]) => ({
            value: type,
            type,
            description: String(count),
            node: undefined,
          }))
      : sortResources(
          nodes.filter((n) => matchesResource(n, term)),
          sort,
        ).map((node) => ({
          value: node.id,
          type: node.type,
          description: node.type,
          node,
        }));
  const values = choices.map((c) => c.value);
  const count = values.filter(checked).length;
  const checkAll = (on: boolean) =>
    change(chooseCandidates(filter, key, values, on, invert));
  const titles = {
    types: "リソース種別",
    ids: "リソース名",
    excludedServices: "サービス",
  };
  return (
    <div
      id={id}
      className="resource-choices"
      role="group"
      aria-label={hide ? "非表示にするリソース" : "絞り込み条件"}
    >
      {hide && (
        <div className="visibility-hint">
          <ListIcon name="hidden" />
          チェックした対象を図から一時的に隠します。
        </div>
      )}
      <div className="choice-mode">
        {choiceOrder.map((k) => (
          <button
            key={k}
            aria-pressed={key === k}
            onClick={() => {
              setKey(k);
              search("");
              show(100);
            }}
          >
            {titles[k]}
            {!!filter[k]?.length &&
              " (" +
                (k === "excludedServices" && !hide ? "除外 " : "") +
                filter[k].length +
                ")"}
          </button>
        ))}
      </div>
      <input
        type="search"
        aria-label="候補を検索"
        placeholder="候補を検索"
        value={text}
        onChange={(e) => {
          search(e.target.value);
          show(100);
        }}
      />
      <div className="choice-bulk">
        <small role="status">
          {term ? "検索結果" : "候補"} {count} / {values.length} 件選択
        </small>
        <button
          disabled={count === values.length}
          onClick={() => checkAll(true)}
        >
          全選択
        </button>
        <button disabled={!count} onClick={() => checkAll(false)}>
          全解除
        </button>
      </div>
      {hide ? (
        filterCount(filter) > selected.size && (
          <small>他の欄でチェックした対象も非表示になります。</small>
        )
      ) : (
        <small>
          {services
            ? "表示するサービスを選択。チェックを外すと除外します。"
            : "選択がなければ、この条件では絞り込みません。"}
        </small>
      )}
      <div className="choice-items" key={key + text}>
        {choices.slice(0, limit).map(({ value, type, node, description }) => (
          <label key={value}>
            <input
              type="checkbox"
              checked={checked(value)}
              onChange={() => change(toggleChoice(filter, key, value))}
            />
            {!services && <ResourceIcon type={type} />}
            <span>
              {node ? (
                <ResourceName node={node} stackLabels={stackLabels} />
              ) : (
                type
              )}
              {node && <small>{description}</small>}
            </span>
            {!node && <small>{description} 件</small>}
          </label>
        ))}
        {!choices.length && <p>一致する候補はありません</p>}
        {choices.length > limit && (
          <button onClick={() => show(limit + 100)}>
            さらに表示（残り {choices.length - limit} 件）
          </button>
        )}
      </div>
    </div>
  );
}

function ResourcePicker(props: PickerProps) {
  const { filter, hide } = props;
  const id = useId();
  const [open, setOpen] = useState(false);
  const picker = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const count = filterCount(filter);
  useEffect(() => {
    if (!open) return;
    const dialog = picker.current?.closest("dialog");
    // A bulk action can disable its own button, moving keyboard focus out
    // of the picker. One Escape should still dismiss only the open menu.
    const cancel = (event: Event) => {
      event.preventDefault();
      setOpen(false);
      trigger.current?.focus();
    };
    const close = (event: Event) => {
      // In a native modal, pressing a label briefly focuses the dialog
      // before its checkbox. Outside pointer presses still close the picker.
      if (event.type === "focusin" && event.target === dialog) return;
      if (!picker.current?.contains(event.target as Node)) setOpen(false);
    };
    dialog?.addEventListener("cancel", cancel);
    document.addEventListener("pointerdown", close);
    document.addEventListener("focusin", close);
    return () => {
      dialog?.removeEventListener("cancel", cancel);
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("focusin", close);
    };
  }, [open]);
  return (
    <div
      className="resource-picker"
      ref={picker}
      onKeyDown={(e) => {
        if (open && e.key === "Escape") {
          e.preventDefault();
          setOpen(false);
          trigger.current?.focus();
        }
      }}
    >
      <button
        ref={trigger}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        className={count ? "active" : ""}
        onClick={() => setOpen(!open)}
      >
        <ListIcon name={hide ? "hidden" : "filter"} />
        {hide ? "非表示" : "絞り込み"}
        {count > 0 && " (" + count + ")"}
        <ListIcon name="down" />
      </button>
      {open && <Choices {...props} id={id} />}
    </div>
  );
}

export function DiagramVisibility(props: ChoiceProps) {
  return (
    <div className="resource-controls diagram-visibility">
      <ResourcePicker {...props} hide />
    </div>
  );
}

export function ResourceTools(props: ChoiceProps) {
  const { filter, change } = props;
  return (
    <div className="resource-controls">
      <div className="resource-search">
        <ListIcon name="search" />
        <input
          type="search"
          aria-label="名前・種類で検索"
          placeholder="名前・種類で検索"
          value={filter.query}
          onChange={(e) => change({ ...filter, query: e.target.value })}
        />
      </div>
      <ResourcePicker {...props} hide={false} />
    </div>
  );
}

export function ResourceTags({ nodes, filter, change, stackLabels }: Props) {
  if (!filterCount(filter) && !filter.query) return null;
  const byId = filter.ids.length
    ? new Map(nodes.map((n) => [n.id, n]))
    : undefined;
  const choices = [
    ...(filter.excludedServices ?? []).map((value) => ({
      key: "excludedServices" as const,
      value,
    })),
    ...filter.types.map((value) => ({ key: "types" as const, value })),
    ...filter.ids.map((value) => ({ key: "ids" as const, value })),
  ];
  return (
    <div className="resource-tags">
      <button onClick={() => change(noFilter)}>すべて解除</button>
      {choices.slice(0, 100).map(({ key, value }) => {
        const node = key === "ids" ? byId?.get(value) : undefined;
        const label = node
          ? resourceName(node)
          : key === "excludedServices"
            ? "除外 " + value
            : value;
        return (
          <button
            key={key + value}
            aria-label={label + " を解除"}
            title={
              (node?.stack_id && stackLabels.get(node.stack_id)) ||
              node?.id ||
              label
            }
            onClick={() => change(toggleChoice(filter, key, value))}
          >
            {key !== "excludedServices" && (
              <ResourceIcon type={node?.type || value} />
            )}
            {label}
            <ListIcon name="close" />
          </button>
        );
      })}
      {choices.length > 100 && (
        <small>ほか {choices.length - 100} 件（絞り込みで変更）</small>
      )}
    </div>
  );
}

const ResourceRow = memo(function ResourceRow({
  n,
  stackLabels,
  selected,
  pick,
}: {
  n: Resource;
  stackLabels: StackLabels;
  selected: boolean;
  pick: (id: string) => void;
}) {
  return (
    <tr className={selected ? "chosen" : ""} onClick={() => pick(n.id)}>
      <td>
        <button aria-current={selected}>
          <ResourceIcon type={n.type} />
          <ResourceName node={n} stackLabels={stackLabels} />
        </button>
      </td>
      <td>{n.type}</td>
    </tr>
  );
});

export function ResourceTable({
  nodes,
  stackLabels,
  filter,
  change,
  selected,
  pick,
  rows,
  sort,
  onSort,
}: Props & {
  selected: string;
  pick: (id: string) => void;
  rows: Resource[];
  sort: ResourceSort;
  onSort: (next: ResourceSort) => void;
}) {
  function heading(column: ResourceSort["column"], label: string) {
    const direction = sort.column === column ? sort.direction : undefined;
    const next = nextResourceSort(sort, column);
    return (
      <th scope="col" aria-sort={direction}>
        <button
          type="button"
          className="resource-sort"
          onClick={() => onSort(next)}
          title={
            label +
            (next.direction === "ascending"
              ? "を昇順に並べ替え"
              : "を降順に並べ替え")
          }
        >
          {label}
          <ListIcon name={direction ?? "sort"} />
        </button>
      </th>
    );
  }

  return (
    <section className="resource-table">
      <ResourceTags
        stackLabels={stackLabels}
        nodes={nodes}
        filter={filter}
        change={change}
      />
      {rows.length ? (
        <table>
          <thead>
            <tr>
              {heading("name", "リソース名")}
              {heading("type", "リソース種別")}
            </tr>
          </thead>
          {listChunks(rows, 60).map(({ items, style }, i) => (
            <tbody
              key={i}
              style={style}
              className={style ? "list-chunk" : undefined}
            >
              {items.map((n) => (
                <ResourceRow
                  stackLabels={stackLabels}
                  key={n.id}
                  n={n}
                  selected={selected === n.id}
                  pick={pick}
                />
              ))}
            </tbody>
          ))}
        </table>
      ) : (
        <div className="resource-empty">
          <ListIcon name="search" />
          <p>条件に一致するリソースはありません。</p>
        </div>
      )}
    </section>
  );
}
