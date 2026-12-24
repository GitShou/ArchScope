import assert from "node:assert/strict";
import test from "node:test";
import { diagnostics } from "../src/operationModel.ts";

const cache = {
  graphs: 1,
  bytes: 3584,
  limit_bytes: 4096,
  files: 3,
  syntax_bytes: 18,
  syntax_limit_bytes: 4096,
  inventories: 1,
};
const job = {
  job: "cf0123456789abcdef012345",
  status: "cancelled",
  stamp: "2026-12-24T00:58:00.001234+00:00",
  code: "SERVER_RESTART",
  stage: "AWS 構成取得",
  duration_ms: 0,
  analysed: 1,
  reused: 1,
  file_hits: 1,
  iac_hits: 1,
};

test("diagnostic JSON projects only usage and the public job fields", () => {
  const report = diagnostics(
    { ...cache, path: "danger" },
    {
      registration: "danger",
      events: Array(24).fill({
        ...job,
        message: "danger",
        options: { token: "danger" },
        provider: "danger",
      }),
    },
  );
  assert.deepEqual(report.cache, cache);
  assert.deepEqual(
    JSON.parse(JSON.stringify(report.events)),
    Array(20).fill(job),
  );
  assert.deepEqual(diagnostics(cache, { events: [] }), { cache, events: [] });
});

test("diagnostics reject unrecognised codes, stages and data smuggled into counters", () => {
  for (const invalid of [
    { job: "A".repeat(24) },
    { status: "constructor" },
    { code: "HTTP_500\nunsafe" },
    { stamp: job.stamp + "unsafe" },
    { stage: "AWS profile" },
    { reused: -1 },
    { duration_ms: "12345" },
    { file_hits: { secret: true } },
  ]) {
    assert.throws(() =>
      diagnostics(cache, { events: [{ ...job, ...invalid }] }),
    );
  }
  assert.throws(() =>
    diagnostics({ ...cache, inventories: ["secret"] }, { events: [job] }),
  );
  assert.throws(() => diagnostics(cache, {}));
});
