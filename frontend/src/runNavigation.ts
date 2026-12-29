import { createContext, useContext, useCallback, useState } from "react";

// Only small, session-local display values belong here. Never cache a graph,
// a draft, a share ticket or authorization when leaving the workspace.
export type SourceCursor = {
  target: string;
  query: string;
  choice: string;
  diagram: boolean;
  status: string;
  limit: number;
};
export const emptySource: SourceCursor = {
  target: "",
  query: "",
  choice: "",
  diagram: false,
  status: "",
  limit: 40,
};
export const sourceKey = (view: string | undefined, run: number) =>
  JSON.stringify(["source", view, run]);
export const diagramKey = (scope: string, run: number) =>
  JSON.stringify(["diagram", scope, run]);

export function remember<T>(values: Map<string, T>, key: string, value: T) {
  if (values.get(key) === value) return values;
  const next = new Map(values);
  next.delete(key);
  next.set(key, value);
  if (next.size > 32) next.delete(next.keys().next().value!);
  return next;
}

export function useDiagramChoice(scope: string, run: number) {
  const [entries, replace] = useState(() => new Map<string, string>());
  const key = diagramKey(scope, run);
  const onDiagramChange = useCallback(
    (id: string) => replace((old) => remember(old, key, id)),
    [key],
  );
  return { initialDiagram: entries.get(key), onDiagramChange };
}

export function useSourceCursor(view: string | undefined, run: number) {
  const [entries, replace] = useState(() => new Map<string, SourceCursor>());
  const key = sourceKey(view, run);
  const change = useCallback(
    (patch: Partial<SourceCursor>) =>
      replace((old) =>
        remember(old, key, { ...(old.get(key) ?? emptySource), ...patch }),
      ),
    [key],
  );
  return { cursor: entries.get(key) ?? emptySource, change };
}

// /runs returns the entire current project, newest first. DB IDs stay in
// selectors and requests. Never show a cross-project ID as a history number.
export function projectRunLabels(runs: readonly { id: number }[]) {
  const labels = new Map(
    runs.map(({ id }, i) => [id, "#" + (runs.length - i)]),
  );
  return (id: number) => labels.get(id) ?? "番号未取得";
}
export const RunLabels = createContext(projectRunLabels([]));
export function useRunLabel() {
  return useContext(RunLabels);
}

export function selectRun(runs: { id: number }[], preferred?: number) {
  const i = Math.max(
    0,
    runs.findIndex((run) => run.id === preferred),
  );
  return { id: runs[i]?.id ?? 0, base: runs[i + 1]?.id ?? 0 };
}

export type Job = {
  job: string;
  run?: number;
  status: string;
  stage?: string;
  round?: number;
  cancelled?: boolean;
  message?: string;
  file_hits?: number;
  analysed: number;
  reused: number;
  resumable: boolean;
};
// A poll sent before the cancellation may arrive after its acknowledgement.
export function mergeJob(current: Job | undefined, incoming: Job): Job {
  if (!current || current.job !== incoming.job) return incoming;
  if (current.status !== "running") return current;
  if (current.cancelled && incoming.status === "running" && !incoming.cancelled)
    return current;
  return incoming;
}
