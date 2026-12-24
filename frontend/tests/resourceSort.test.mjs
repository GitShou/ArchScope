import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultResourceSort,
  nextResourceSort,
  sortResources,
} from "../src/resourceSort.ts";
import {
  filterResources,
  matchesResource,
  noFilter,
} from "../src/resourceFilter.ts";

const vm = "AWS::EC2::Instance",
  sg = "AWS::EC2::SecurityGroup";
const nodes = [
  { id: "sg", logical_id: "Access", type: sg },
  { id: "vm10", logical_id: "Web10", type: vm },
  { id: "vm2", logical_id: "Z", type: vm, annotation: { label: "web2" } },
  { id: "vm1", logical_id: "Web1", type: vm, annotation: { label: "" } },
];
const ids = (sort, rows = nodes) =>
  sortResources(rows, sort).map((node) => node.id);
const byName = nextResourceSort(defaultResourceSort, "name");

test("default type order groups exact types then naturally sorts displayed names without changing source order", () => {
  assert.deepEqual(ids(defaultResourceSort), ["vm1", "vm2", "vm10", "sg"]);
  assert.deepEqual(
    nodes.map((n) => n.id),
    ["sg", "vm10", "vm2", "vm1"],
  );
});
test("a new column starts ascending, repeated activation toggles only that column", () => {
  assert.deepEqual(ids(byName), ["sg", "vm1", "vm2", "vm10"]);
  const descending = nextResourceSort(byName, "name");
  assert.deepEqual(ids(descending), ["vm10", "vm2", "vm1", "sg"]);
  assert.deepEqual(nextResourceSort(descending, "name"), byName);
  assert.deepEqual(nextResourceSort(descending, "type"), defaultResourceSort);
  assert.deepEqual(ids(nextResourceSort(defaultResourceSort, "type")), [
    "sg",
    "vm1",
    "vm2",
    "vm10",
  ]);
});
test("Japanese display labels and repeated names across repositories and stacks have a deterministic order", () => {
  const shared = {
    type: vm,
    logical_id: "App",
    repository: "app",
    stack_id: "stack2",
    annotation: { label: "サーバー2" },
  };
  const rows = [
    { ...shared, id: "b" },
    { ...shared, id: "repo", repository: "web" },
    { ...shared, id: "stack", stack_id: "stack10" },
    { ...shared, id: "a" },
    { ...shared, id: "ten", annotation: { label: "サーバー10" } },
  ];
  const expected = ["a", "b", "stack", "repo", "ten"];
  assert.deepEqual(ids(byName, rows), expected);
  assert.deepEqual(ids(byName, rows.reverse()), expected);
});
test("sorting respects combined list filters and handles empty results", () => {
  const rows = filterResources(nodes, {
    ...noFilter,
    types: [vm],
    ids: ["sg", "vm1", "vm10"],
    query: "web",
  });
  assert.deepEqual(ids(nextResourceSort(byName, "name"), rows), [
    "vm10",
    "vm1",
  ]);
  assert.deepEqual(ids(defaultResourceSort, []), []);
});

test("searching resource names preserves list order across the first 100 choices", () => {
  const candidates = Array.from({ length: 102 }, (_, i) => ({
    id: String(102 - i),
    type: vm,
    logical_id: "Instance" + i,
    annotation: { label: "Web" + (102 - i) },
  }));
  const all = [...candidates, { id: "other", type: vm, logical_id: "App" }];
  const matching = all.filter((n) => matchesResource(n, "web"));
  for (const sort of [defaultResourceSort, nextResourceSort(byName, "name")]) {
    const choices = ids(sort, matching);
    assert.deepEqual(
      choices,
      ids(sort, all).filter((id) => id !== "other"),
    );
    assert.deepEqual(
      choices.slice(99),
      sort.direction === "ascending" ? ["100", "101", "102"] : ["3", "2", "1"],
    );
  }
});
