import { useEffect, useRef, useState } from "react";
import { request as api, type Options } from "./settings";
import { analysisRequest, type ActiveSettings } from "./settingsDraft";
import type { Inputs } from "./cloudformation";
import { selectRun, mergeJob, type Job } from "./runNavigation";

const jobError =
  "解析ジョブの状態を取得できません。解析を再送せずに確認できます。";
const historyError =
  "解析履歴を更新できません。表示中の履歴は最新でない可能性があります。";
const delay = () => new Promise((resolve) => setTimeout(resolve, 350));

export type Run = { id: number; stamp: string; count: number; partial: number };
export const runStamp = (r: Run) => new Date(r.stamp).toLocaleString("ja-JP");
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
  const [checking, check] = useState(!offline);
  const task = useRef(0);
  const selection = useRef(0);
  const monitored = useRef<{ job: string; selected: number } | undefined>(
    undefined,
  );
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
  async function updateResult(epoch: number, selected: number, state: Job) {
    try {
      const partial = state.status === "cancelled";
      if (partial && !state.run) return;
      const changed = await refresh(epoch, selected, state.run, partial);
      if (task.current === epoch) {
        setMonitorError("");
        if (changed && !partial) view(0);
      }
    } catch {
      if (task.current === epoch) setMonitorError(historyError);
    }
  }
  async function run(
    opts?: Options,
    resume?: string,
    existing?: string,
    cfn = inputs,
    localOnly = false,
  ) {
    if (!existing && (checking || monitorError)) {
      if (opts) throw Error(monitorError || "解析ジョブの状態を確認中です");
      return;
    }
    const epoch = ++task.current,
      selected =
        existing && existing === monitored.current?.job
          ? monitored.current.selected
          : selection.current;
    if (!existing) {
      monitored.current = undefined;
      setJob(undefined);
    }
    wait(true);
    warn("");
    let submitting = false;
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
        submitting = true;
        key = (
          await api<{ job: string }>(
            resume ? "jobs/" + resume + "/resume" : "jobs",
            "POST",
            payload,
          )
        ).job;
        submitting = false;
      }
      if (task.current !== epoch) return;
      monitored.current = { job: key, selected };
      let retrying = false;
      while (task.current === epoch) {
        let state: Job;
        try {
          state = await api<Job>("jobs/" + key);
          retrying = false;
        } catch {
          if (task.current !== epoch) return;
          if (retrying) {
            setJob(undefined);
            setMonitorError(jobError);
            return;
          }
          // Retry only the status read. A second POST could repeat AWS or AI work.
          retrying = true;
          await delay();
          continue;
        }
        if (task.current !== epoch) return;
        setJob((current) => mergeJob(current, state));
        if (state.status === "failed") throw Error(state.message || "解析失敗");
        if (state.status === "cancelled" || state.status === "completed") {
          await updateResult(epoch, selected, state);
          return;
        }
        await delay();
      }
    } catch (e) {
      if (task.current !== epoch) return;
      if (submitting) void synchronize(true);
      if (opts) throw e;
      warn(String(e));
    } finally {
      if (task.current === epoch) wait(false);
    }
  }
  async function synchronize(keep = false) {
    const epoch = ++task.current;
    const selected = selection.current;
    check(true);
    setMonitorError("");
    // Fetch the current job first. A completion between requests is then
    // accounted for either by the monitor or by the subsequent history read.
    let current: Job | undefined;
    try {
      current = await api<Job>("jobs");
    } catch {
      if (task.current === epoch) setMonitorError(jobError);
    }
    if (task.current !== epoch) return;
    // Initial history may still be loading while the user configures the project.
    // During recovery keep submissions blocked until the history is reconciled.
    if (!keep) check(false);
    wait(current?.status === "running");
    setJob(current?.job ? current : undefined);
    const previous = monitored.current;
    try {
      if (
        previous &&
        current?.job === previous.job &&
        current.status === "completed"
      )
        await updateResult(epoch, previous.selected, current);
      else await refresh(epoch, selected, undefined, keep);
    } catch {
      if (task.current === epoch && current) setMonitorError(historyError);
    }
    if (task.current !== epoch) return;
    check(false);
    if (current?.status === "running")
      void run(undefined, undefined, current.job);
  }
  useEffect(() => {
    if (offline) return;
    void synchronize();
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
    checking,
    reconnect: () => synchronize(true),
    cancel,
  };
}
