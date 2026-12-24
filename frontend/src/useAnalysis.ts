import { useEffect, useRef, useState } from "react";
import { request as api, type Options } from "./settings";
import { analysisRequest, type ActiveSettings } from "./settingsDraft";
import type { Inputs } from "./cloudformation";
import { selectRun, mergeJob, type Job } from "./runNavigation";

export type Run = { id: number; stamp: string; count: number; partial: number };
type History = ActiveSettings & {
  view_key?: string;
  server_edits?: boolean;
  repo: string;
  config: string | null;
  runs: Run[];
};

export function useAnalysis(
  offline: boolean,
  inputs: Inputs,
  warn: (message: string) => void,
  view: (tab: number) => void,
) {
  const [history, setHistory] = useState<History>({
    repo: "",
    runs: [],
    config: null,
  });
  const [id, select] = useState(offline ? 1 : 0);
  const [base, setBase] = useState(0);
  const [job, setJob] = useState<Job>();
  const [busy, wait] = useState(false);
  const task = useRef(0);
  const selection = useRef(0);
  const shown = useRef(id);
  const settings = useRef<ActiveSettings | undefined>(undefined);
  const [monitorError, setMonitorError] = useState("");
  function setId(value: number) {
    selection.current++;
    shown.current = value;
    select(value);
  }
  function onSaved(next: ActiveSettings) {
    settings.current = next;
    setHistory((current) => ({ ...current, ...next }));
  }
  async function refresh(
    epoch: number,
    selected: number,
    preferred?: number,
    keep = false,
  ) {
    const version = settings.current;
    const next = await api<History>("runs");
    if (task.current !== epoch) return false;
    // Preserve only settings saved while the request was pending. The
    // project identity and storage scope always come from the server.
    setHistory(
      version === settings.current ? next : { ...next, ...settings.current },
    );
    if (
      selection.current !== selected ||
      (keep && next.runs.some((r) => r.id === shown.current))
    )
      return false;
    const target = selectRun(next.runs, preferred);
    shown.current = target.id;
    select(target.id);
    setBase(target.base);
    return true;
  }
  async function run(
    opts?: Options,
    resume?: string,
    existing?: string,
    cfn = inputs,
    localOnly = false,
  ) {
    const epoch = ++task.current,
      selected = selection.current;
    setMonitorError("");
    setJob(undefined);
    wait(true);
    warn("");
    try {
      let key = existing;
      if (!key) {
        const cfn_inputs = Object.keys(cfn).length ? cfn : undefined;
        const payload = resume
          ? undefined
          : opts
            ? { ...opts, cfn_inputs }
            : await analysisRequest(history, localOnly, cfn_inputs, (body) =>
                api("preview", "POST", body),
              );
        if (task.current !== epoch) return;
        key = (
          await api<{ job: string }>(
            resume ? "jobs/" + resume + "/resume" : "jobs",
            "POST",
            payload,
          )
        ).job;
      }
      while (task.current === epoch) {
        const state = await api<Job>("jobs/" + key);
        if (task.current !== epoch) return;
        setJob((current) => mergeJob(current, state));
        if (state.status === "failed") throw Error(state.message || "解析失敗");
        if (state.status === "cancelled") {
          if (state.run) await refresh(epoch, selected, state.run, true);
          return;
        }
        if (state.status === "completed") {
          if (await refresh(epoch, selected, state.run)) view(0);
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 350));
      }
    } catch (e) {
      if (task.current !== epoch) return;
      if (opts) throw e;
      warn(String(e));
    } finally {
      if (task.current === epoch) wait(false);
    }
  }
  useEffect(() => {
    if (offline) return;
    const epoch = ++task.current;
    // Fetch the current job first. A completion between requests is then
    // accounted for either by the monitor or by the subsequent history read.
    async function initialize() {
      let current: Job | undefined;
      try {
        current = await api<Job>("jobs");
      } catch {
        if (task.current === epoch)
          setMonitorError(
            "解析ジョブの状態を取得できません。再読み込みしてください。",
          );
      }
      if (task.current !== epoch) return;
      await refresh(epoch, selection.current);
      if (task.current !== epoch) return;
      if (current?.status === "running")
        void run(undefined, undefined, current.job);
      else if (current?.job) setJob(current);
    }
    initialize().catch((e) => {
      if (task.current === epoch) warn(String(e));
    });
    return () => {
      task.current++;
    };
  }, [offline]);
  async function cancel() {
    if (job?.status !== "running" || job.cancelled) return;
    const epoch = task.current;
    try {
      const result = await api<Job>("jobs/" + job.job + "/cancel", "POST");
      if (task.current === epoch)
        setJob((current) =>
          current?.job === job.job && current.status === "running"
            ? result
            : current,
        );
    } catch (e) {
      if (epoch === task.current) throw e;
    }
  }
  return {
    history,
    id,
    setId,
    base,
    setBase,
    job,
    busy,
    run,
    runLocal: (values = inputs) =>
      run(undefined, undefined, undefined, values, true),
    onSaved,
    monitorError,
    cancel,
  };
}
