import assert from "node:assert/strict";
import test from "node:test";
import {
  diagramKey,
  sourceKey,
  remember,
  emptySource,
  selectRun,
  projectRunLabels,
  mergeJob,
} from "../src/runNavigation.ts";

test("source and diagram choices are isolated by project, view and run", () => {
  const key = sourceKey("p", 1);
  const cursor = {
    ...emptySource,
    query: "orders",
    choice: "last",
    diagram: true,
  };
  const saved = remember(new Map(), key, cursor);
  for (const other of [
    sourceKey("q", 1),
    sourceKey("p", 2),
    diagramKey("p", 1),
  ]) {
    assert.equal(saved.has(other), false);
  }
  assert.notEqual(diagramKey("a|1", 2), diagramKey("a", 12));
  assert.notEqual(diagramKey("a", 2), diagramKey("b", 2));
  const reset = remember(saved, key, emptySource);
  assert.deepEqual(saved.get(key), cursor);
  assert.equal(reset.get(key).query, "");
});
test("only the last 32 changed views are held in this session", () => {
  let m = new Map();
  for (let i = 0; i < 32; i++) m = remember(m, String(i), "work");
  m = remember(m, "0", "named");
  assert.equal(remember(m, "0", "named"), m);
  m = remember(m, "32", "work");
  assert.equal(m.size, 32);
  assert.equal(m.get("0"), "named");
  assert.equal(m.has("1"), false);
});
test("a completed analysis selects its own result and compares the previous run", () => {
  const runs = [{ id: 8 }, { id: 6 }, { id: 3 }];
  assert.deepEqual(selectRun(runs, 6), { id: 6, base: 3 });
  assert.deepEqual(selectRun(runs, 3), { id: 3, base: 0 });
  assert.deepEqual(selectRun(runs, 2), { id: 8, base: 6 });
  assert.deepEqual(selectRun([]), { id: 0, base: 0 });
});

test("late status updates cannot undo cancellation or a terminal result", () => {
  const old = { job: "first", status: "running", cancelled: false };
  const confirmed = { ...old, cancelled: true };
  const stopped = { ...old, status: "cancelled", run: 2 };
  const next = { ...old, job: "second" };
  assert.equal(mergeJob(confirmed, old), confirmed);
  assert.equal(mergeJob(confirmed, stopped), stopped);
  assert.equal(mergeJob(stopped, old), stopped);
  assert.equal(mergeJob(stopped, next), next);
});

test("history labels count only the current project, including partial runs and legacy IDs", () => {
  const first = [{ id: 7 }, { id: 3, partial: true }, { id: 1 }];
  const before = projectRunLabels(first);
  const after = projectRunLabels([{ id: 13 }, ...first]);
  assert.deepEqual(
    first.map((r) => before(r.id)),
    ["#3", "#2", "#1"],
  );
  assert.equal(after(3), "#2");
  assert.equal(after(13), "#4");
  assert.equal(projectRunLabels([{ id: 12 }, { id: 5 }])(5), "#1");
  assert.equal(after(5), "番号未取得");
  assert.deepEqual(selectRun(first, 7), { id: 7, base: 3 });
});
