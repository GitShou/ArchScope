import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";

const code = buildSync({
  entryPoints: [
    fileURLToPath(new URL("../src/workspaceNavigation.ts", import.meta.url)),
  ],
  write: false,
  bundle: true,
  platform: "node",
  format: "cjs",
}).outputFiles[0].text;
const module = {};
Function("module", "require", code)(module, createRequire(import.meta.url));
const { workspaceNavigation: move, initialWorkspace } = module.exports;

const hidden = { ids: ["bucket"], types: ["AWS::EC2::Instance"], query: "" };
const filter = {
  ids: ["function"],
  types: [],
  query: "api",
  excludedServices: ["RDS"],
};
const old = {
  ...initialWorkspace({
    repository: "a",
    stack: "root",
    depth: 2,
    hide: hidden,
    sel: "first",
  }),
  extraCards: ["second"],
  listFilter: filter,
  focusFilter: filter,
  sourceSite: { node: "first" },
};
for (const [action, keep] of [
  [{ type: "diagram", mode: 1 }, true],
  [{ type: "depth", depth: 4 }, true],
  [{ type: "stack", stack: "child" }, true],
  [{ type: "repository", repository: "b", stackOwner: "a" }, false],
  [{ type: "history" }, false],
  [{ type: "instances", expand: true }, false],
]) {
  test(`${action.type} ${keep ? "retains" : "clears"} temporary visibility`, () => {
    const next = move(old, action);
    assert.deepEqual(next.hide, keep ? hidden : initialWorkspace().hide);
    if (action.type !== "diagram") {
      assert.equal(next.selection, "");
      assert.deepEqual(next.extraCards, []);
    }
    assert.deepEqual(old.hide.ids, ["bucket"]);
  });
}

test("the active project, run, repository and list have separate filter lifetimes", () => {
  const sorted = move(old, {
    type: "sort",
    sort: { column: "name", direction: "descending" },
    activeRow: "row",
  });
  assert.equal(sorted.selection, "first");
  assert.equal(sorted.rowSelection, "row");
  const next = move(sorted, {
    type: "repository",
    repository: "b",
    stackOwner: "a",
  });
  assert.equal(next.stack, "");
  assert.deepEqual(next.listFilter, { query: "api", ids: [], types: [] });
  assert.equal(
    move(sorted, { type: "repository", repository: "", stackOwner: "a" }).stack,
    "root",
  );
  const history = move(next, { type: "history" });
  assert.equal(history.sourceSite, undefined);
  assert.equal(history.listFilter.query, "");
  assert.equal(history.listSort.direction, "descending");
  assert.equal(history.choice, 2);
  const fresh = initialWorkspace();
  assert.equal(fresh.listSort.direction, "ascending");
  assert.equal(fresh.choice, undefined);
  assert.equal(fresh.repository, "");
});

test("show all does not clear saved search, focused scope or selection", () => {
  const next = move(old, {
    type: "visibility",
    filter: initialWorkspace().hide,
  });
  assert.deepEqual(next, { ...old, hide: initialWorkspace().hide });
});

test("source or diagnostic jumps only clear temporary hide across repositories", () => {
  const local = move(old, {
    type: "details",
    id: "row",
    repository: "a",
    step: { node: "row" },
  });
  assert.deepEqual(local.hide, hidden);
  assert.equal(local.selection, "first");
  assert.equal(local.rowSelection, "row");
  assert.deepEqual(local.listFilter.ids, ["row"]);
  const other = move(local, { type: "details", id: "next", repository: "b" });
  assert.equal(other.repository, "");
  assert.equal(other.sourceSite, undefined);
  assert.deepEqual(other.hide.ids, []);
  assert.deepEqual(other.focusFilter.ids, []);
});

test("navigation to a card, aggregate member or adjustment reveals its destination", () => {
  const target = {
    mode: 1,
    depth: 4,
    repository: "",
    stack: "",
    filter,
    nearby: true,
  };
  const result = move(old, {
    type: "resource",
    id: "bucket",
    target,
    individual: false,
  });
  assert.deepEqual(result.hide.ids, []);
  assert.equal(result.selection, "bucket");
  assert.equal(result.mode, 1);
  assert.equal(result.choice, 4);
  assert.deepEqual(result.listFilter, { query: "api", ids: [], types: [] });
  const member = move(old, { type: "member", id: "bucket", isolate: true });
  assert.deepEqual(member.hide.ids, []);
  assert.deepEqual(member.focusFilter.ids, ["bucket"]);
  assert.equal(member.nearby, false);
  assert.equal(member.choice, 4);
  const adjust = move(old, { type: "adjust" });
  assert.deepEqual(adjust.hide.ids, []);
  assert.equal(adjust.selection, "");
  assert.equal(adjust.choice, 2);
});
