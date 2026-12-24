// The same allowlist applies to the on-screen log and its JSON copy. Do not
// serialize responses wholesale: job details can contain paths and messages.
function record(value: unknown) {
  if (value && typeof value === "object" && !Array.isArray(value))
    return value as Record<string, unknown>;
  throw Error("Invalid record");
}

function count(value: unknown) {
  if (typeof value === "number" && Number.isSafeInteger(value) && value >= 0)
    return value;
  throw Error("Invalid count");
}

function token(value: unknown, pattern: RegExp) {
  if (typeof value === "string" && pattern.test(value)) return value;
  throw Error("Invalid token");
}

export function cacheUsage(input: unknown) {
  const data = record(input);
  return {
    graphs: count(data.graphs),
    bytes: count(data.bytes),
    limit_bytes: count(data.limit_bytes),
    files: count(data.files),
    syntax_bytes: count(data.syntax_bytes),
    syntax_limit_bytes: count(data.syntax_limit_bytes),
    inventories: count(data.inventories),
  };
}

export const jobStates = {
  running: "実行中",
  completed: "完了",
  cancelled: "中断",
  failed: "失敗",
};

function diagnostic(input: unknown) {
  const data = record(input);
  const status = data.status;
  if (typeof status !== "string" || !Object.hasOwn(jobStates, status))
    throw Error("Invalid status");
  const stamp = token(
    data.stamp,
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/,
  );
  if (!Number.isFinite(Date.parse(stamp))) throw Error("Invalid stamp");
  return {
    job: token(data.job, /^[a-f0-9]{24}$/),
    stamp,
    status: status as keyof typeof jobStates,
    stage: token(
      data.stage,
      /^(静的解析|履歴保存|調査計画・評価|待機中|AWS 構成取得|AI 解析)$/,
    ),
    code:
      data.code == null
        ? undefined
        : token(
            data.code,
            /^(HTTP_[45]\d\d|JOB_FAILED|DATABASE_ERROR|SERVER_RESTART)$/,
          ),
    run: data.run == null ? undefined : count(data.run),
    duration_ms: count(data.duration_ms),
    analysed: count(data.analysed),
    reused: count(data.reused),
    file_hits: count(data.file_hits),
    iac_hits: count(data.iac_hits),
  };
}

export function diagnostics(cache: unknown, log: unknown) {
  const { events } = record(log);
  if (!Array.isArray(events)) throw Error("Invalid log");
  return {
    cache: cacheUsage(cache),
    events: events.slice(0, 20).map(diagnostic),
  };
}
