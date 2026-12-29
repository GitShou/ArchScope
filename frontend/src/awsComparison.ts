// History can predate these values or have lost an optional field. Only
// explicit comparison results count as evidence; inventory-only "unpaired"
// rows are a separate display group.
export const comparisonLabels = {
  changed: "設定変更",
  not_found: "指定IDなし",
  unknown: "判定不能",
  present: "存在確認",
} as const;
type ComparisonStatus = keyof typeof comparisonLabels;

export function comparisonStatus(value: unknown): ComparisonStatus {
  return typeof value === "string" && Object.hasOwn(comparisonLabels, value)
    ? (value as ComparisonStatus)
    : "unknown";
}

export function comparisonLabel(value: unknown) {
  return comparisonLabels[comparisonStatus(value)];
}
