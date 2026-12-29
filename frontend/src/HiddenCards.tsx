import {
  type Resource,
  type ResourceFilter,
  noFilter,
  chooseCandidates,
  toggleChoice,
} from "./resourceFilter";
import { resourceName } from "./resourceSort";
import { ListIcon } from "./ResourceList";

export function HideSelection({
  ids,
  filter,
  change,
}: {
  ids: string[];
  filter: ResourceFilter;
  change: (filter: ResourceFilter) => void;
}) {
  return (
    <button
      disabled={!ids.length}
      onClick={() => change(chooseCandidates(filter, "ids", ids, true))}
    >
      {ids.length > 1
        ? "選択中の" + ids.length + "件を一時的に隠す"
        : "このカードを一時的に隠す"}
    </button>
  );
}

export function HiddenCards({
  nodes,
  filter,
  change,
  count,
}: {
  nodes: Resource[];
  filter: ResourceFilter;
  change: (filter: ResourceFilter) => void;
  count: number;
}) {
  const names = new Map(nodes.map((n) => [n.id, resourceName(n)]));
  const tags = [
    ...filter.ids.map((value) => ({
      key: "ids" as const,
      value,
      label:
        names.get(value) ??
        (value.startsWith("summary:") ? "別の図の集約カード" : value),
    })),
    ...filter.types.map((value) => ({
      key: "types" as const,
      value,
      label: value,
    })),
    ...(filter.excludedServices ?? []).map((value) => ({
      key: "excludedServices" as const,
      value,
      label: value,
    })),
  ];
  return (
    <div className="resource-tags">
      <button onClick={() => change(noFilter)}>すべて再表示</button>
      <small>この図で {count} 件を非表示</small>
      {tags.slice(0, 100).map(({ key, value, label }) => (
        <button
          key={key + value}
          title={label}
          aria-label={label + " の非表示を解除"}
          onClick={() => change(toggleChoice(filter, key, value))}
        >
          {label}
          <ListIcon name="close" />
        </button>
      ))}
      {tags.length > 100 && (
        <small>ほか {tags.length - 100} 件（「非表示」で変更）</small>
      )}
    </div>
  );
}
