import { useState, type ReactNode } from "react";

// The caller keys each notice by the job or analysis run it describes.
// Closing a notice never changes the job, result or partial-analysis flag.
export function AnalysisNotice({
  children,
  label,
  status,
  warning = false,
}: {
  children: ReactNode;
  label: string;
  status?: string;
  warning?: boolean;
}) {
  const [closed, setClosed] = useState(false);
  const dismissible =
    !warning && (status === undefined || status === "completed");
  if (dismissible && closed) return null;
  const action = label + "の通知を閉じる";
  return (
    <div
      className={dismissible ? "usage analysis-notice" : "usage"}
      role={warning ? "alert" : "status"}
      data-status={status}
    >
      {children}
      {dismissible && (
        <button
          type="button"
          className="notice-close"
          aria-label={action}
          title={action}
          onClick={() => setClosed(true)}
        >
          <span aria-hidden="true">×</span>
        </button>
      )}
    </div>
  );
}
