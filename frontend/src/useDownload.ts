import { useLayoutEffect, useRef, useState } from "react";

// A response for the previous sharing scope must never start a download.
export function useDownload(
  scope: string,
  rows: readonly unknown[],
  items: readonly unknown[],
) {
  const active = useRef<AbortController | null>(null);
  const [pending, setPending] = useState("");
  const [error, report] = useState("");
  useLayoutEffect(() => {
    setPending("");
    report("");
    return () => {
      active.current?.abort();
      active.current = null;
    };
  }, [scope, rows, items]);

  async function start(
    kind: string,
    save: (signal: AbortSignal) => Promise<void>,
  ) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setPending(kind);
    report("");
    try {
      await save(controller.signal);
    } catch (e) {
      if (!controller.signal.aborted) report(String(e));
    } finally {
      if (active.current === controller) {
        active.current = null;
        setPending("");
      }
    }
  }
  return { start, pending, error, report };
}
