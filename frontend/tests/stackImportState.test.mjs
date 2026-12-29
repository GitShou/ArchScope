import test from "node:test";
import assert from "node:assert/strict";
import { stackPage, stackPreviewSession } from "../src/stackImportState.ts";

test("closing or resetting during batch retrieval discards the late server preview", async () => {
  const discarded = [];
  const old = stackPreviewSession((id) => discarded.push(id));
  const pending = Promise.resolve("late").then((id) => old.accept(id));
  old.close();
  const fresh = stackPreviewSession((id) => discarded.push(id));
  assert.equal(fresh.accept("current"), true);
  assert.equal(await pending, false);
  assert.deepEqual(discarded, ["late"]);
  fresh.close();
  assert.deepEqual(discarded, ["late", "current"]);
});

test("a preview is discarded only once on clear, replacement or close", () => {
  const discarded = [];
  const session = stackPreviewSession((id) => discarded.push(id));
  session.accept("first");
  session.accept("first");
  assert.deepEqual(discarded, []);
  session.accept("second");
  assert.deepEqual(discarded, ["first"]);
  session.clear();
  session.close();
  assert.deepEqual(discarded, ["first", "second"]);
});

test("paging retains existing selections but a fresh list drops unavailable stacks", () => {
  const more = stackPage(["B", "A"], ["B", "C"], ["B", "A"]);
  assert.deepEqual(more.stacks, ["A", "B", "C"]);
  assert.deepEqual(more.selected, ["B", "A"]);
  assert.deepEqual(stackPage([], ["B", "D"], more.selected).selected, ["B"]);
});
