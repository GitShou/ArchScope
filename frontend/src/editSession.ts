import { useEffect, useReducer, useRef, useState } from "react";
import { request } from "./settings";
import {
  clear,
  recordEdit,
  stepEdit,
  type Edit,
  type EditHistory,
} from "./editModel";
import { openEditStore, openProjectEdits } from "./editsFile";

type ProjectStore = ReturnType<typeof openProjectEdits>;
type View = EditHistory & {
  scope: string;
  project?: ProjectStore;
  browser?: ReturnType<typeof openEditStore>;
};

export function useEditSession(
  scope: string,
  embedded: Edit | null | undefined,
  server: boolean,
) {
  const memory = useRef(new Map<string, Edit>());
  const projects = useRef(new Map<string, ProjectStore>());
  const unsaved = useRef(new Map<string, Edit>());
  const [view, setView] = useState<View>();
  const active = useRef<View | undefined>(undefined);
  const [, changed] = useReducer((n: number) => n + 1, 0);
  const [revision, reload] = useReducer((n: number) => n + 1, 0);
  const online = server && embedded === undefined;

  function acquire(key: string) {
    let project = projects.current.get(key);
    // A failed destination prefetch has no visible retry button.
    if (
      !project ||
      (key !== scope &&
        (project.state === "load_failed" || project.state === "legacy_failed"))
    ) {
      project = openProjectEdits(
        key,
        request,
        () => openEditStore(key).data,
        changed,
      );
      projects.current.set(key, project);
    }
    return project;
  }
  useEffect(() => {
    let alive = true;
    active.current = undefined;
    const project = online ? acquire(scope) : undefined;
    async function load() {
      let browser: View["browser"];
      let edit: Edit | undefined;
      if (project) {
        await project.loaded;
        if (!alive) return;
        edit = project.edit;
      } else if (embedded !== undefined) {
        edit = memory.current.get(scope) ?? embedded ?? clear;
      } else if (unsaved.current.has(scope)) {
        edit = unsaved.current.get(scope);
      } else {
        try {
          browser = openEditStore(scope);
          edit = browser.data;
        } catch {
          // Keep the unedited diagram visible, without a writer.
        }
      }
      const current = {
        scope,
        steps: [edit ?? clear],
        index: 0,
        browser,
        project,
      };
      active.current = current;
      setView(current);
    }
    void load();
    return () => {
      alive = false;
      active.current = undefined;
      // Keep a queued write or an unsaved draft alive across a diagram change.
      if (
        project &&
        project.state !== "saving" &&
        project.state !== "write_failed" &&
        projects.current.get(scope) === project
      )
        projects.current.delete(scope);
    };
  }, [scope, embedded, online, revision]);

  const current =
    view?.scope === scope && !!view.project === online ? view : undefined;
  const project = current?.project;
  const browserOnly = current && !project && embedded === undefined;
  const state =
    browserOnly && !current.browser
      ? unsaved.current.has(scope)
        ? "write_failed"
        : "read_only"
      : project?.state;
  const loading = !current;
  const available =
    !!current && state !== "load_failed" && state !== "legacy_failed";
  const ready = available && state !== "write_failed" && state !== "read_only";
  const data = current?.steps[current.index] ?? clear;
  const pending = [...projects.current.values()].filter(
    (p) => p.state === "write_failed" || p.state === "saving",
  );
  const dirty = pending.length > 0 || unsaved.current.size > 0;
  useEffect(() => {
    if (!dirty) return;
    function preventLoss(e: BeforeUnloadEvent) {
      e.preventDefault();
      e.returnValue = true;
    }
    window.addEventListener("beforeunload", preventLoss);
    return () => window.removeEventListener("beforeunload", preventLoss);
  }, [dirty]);

  function commit(history: EditHistory) {
    // Also reject slow file imports after a scope change or another edit.
    if (
      !ready ||
      !current ||
      active.current !== current ||
      project?.state === "write_failed"
    )
      return;
    const next = { ...current, ...history };
    const edit = next.steps[next.index];
    if (project) void project.save(edit);
    else if (embedded !== undefined) memory.current.set(scope, edit);
    else if (current.browser) {
      try {
        current.browser.save(edit);
      } catch {
        unsaved.current.set(scope, edit);
        next.browser = undefined;
      }
    }
    active.current = next;
    setView(next);
  }
  function retry() {
    if (
      state !== "load_failed" &&
      state !== "legacy_failed" &&
      state !== "read_only" &&
      state !== "write_failed"
    )
      return;
    if (
      state === "write_failed" &&
      !window.confirm("未保存の変更を破棄して保存済みの編集を読み直しますか？")
    )
      return;
    if (project) projects.current.delete(scope);
    else unsaved.current.delete(scope);
    active.current = undefined;
    setView(undefined);
    reload();
  }
  function read(key: string, initial?: Edit | null) {
    if (online) {
      // The current view can have finished loading while navigation awaited it.
      const next = projects.current.get(key);
      if (
        !next ||
        next.state === "load_failed" ||
        next.state === "legacy_failed" ||
        next.state === "loading"
      )
        return;
      return next.edit ?? clear;
    }
    if (key === scope) return available ? data : undefined;
    if (initial !== undefined)
      return memory.current.get(key) ?? initial ?? clear;
    if (unsaved.current.has(key)) return unsaved.current.get(key);
    try {
      return openEditStore(key).data ?? clear;
    } catch {
      return;
    }
  }
  return {
    data,
    ready,
    loading,
    available,
    state,
    read,
    retry,
    skipLegacy: project?.skipLegacy,
    legacy: project?.legacy,
    failedElsewhere:
      [...unsaved.current.keys()].some((key) => key !== scope) ||
      pending.some((p) => p !== project && p.state === "write_failed"),
    prepare: (key: string) => (online ? acquire(key).loaded : undefined),
    canUndo: ready && !!current?.index,
    canRedo: ready && !!current && current.index + 1 < current.steps.length,
    move: (delta: number) => current && commit(stepEdit(current, delta)),
    update: (change: Partial<Edit>) =>
      current && commit(recordEdit(current, change)),
  };
}
