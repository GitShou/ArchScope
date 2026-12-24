import test from "node:test";
import assert from "node:assert/strict";
import {
  filterResources,
  noFilter,
  toggleChoice,
  typeCounts,
} from "../src/resourceFilter.ts";

const vm = "AWS::EC2::Instance",
  sg = "AWS::EC2::SecurityGroup";
const nodes = [
  {
    id: "a",
    logical_id: "Web",
    type: vm,
    repository: "Front",
    annotation: { label: "公開サーバー" },
  },
  { id: "b", logical_id: "Web", type: vm, repository: "Back" },
  { id: "c", logical_id: "WebRules", type: sg, state: "false" },
  { id: "d", logical_id: "Api", type: "CI::Endpoint::HTTP" },
];
const ids = (filter) =>
  filterResources(nodes, { ...noFilter, ...filter }).map((n) => n.id);

test("empty selection keeps all resources and counts distinct types within the repository", () => {
  assert.deepEqual(ids({}), ["a", "b", "c", "d"]);
  assert.deepEqual(typeCounts(nodes.slice(1)), [
    [vm, 1],
    [sg, 1],
    ["CI::Endpoint::HTTP", 1],
  ]);
  assert.equal(new Map(typeCounts(nodes)).get(vm), 2);
});
test("exact types and individual IDs each allow multiple choices and intersect with text", () => {
  assert.deepEqual(ids({ types: [sg, vm] }), ["a", "b", "c"]);
  assert.deepEqual(ids({ ids: ["b", "d"] }), ["b", "d"]);
  assert.deepEqual(
    ids({
      ids: ["a", "c", "d"],
      types: [vm, "CI::Endpoint::HTTP"],
      query: " Web ",
    }),
    ["a"],
  );
  assert.deepEqual(ids({ ids: ["a"], types: [sg] }), []);
});
test("text matches labels, repositories and types ignoring case", () => {
  assert.deepEqual(ids({ query: "公開" }), ["a"]);
  assert.deepEqual(ids({ query: "back" }), ["b"]);
  assert.deepEqual(ids({ query: "ec2" }), ["a", "b", "c"]);
});
test("removing the last choice restores that group without losing other criteria", () => {
  const first = toggleChoice({ ...noFilter, query: "web" }, "types", vm);
  const second = toggleChoice(first, "ids", "a");
  assert.deepEqual(ids(second), ["a"]);
  assert.deepEqual(toggleChoice(second, "ids", "a"), first);
  assert.deepEqual(ids(first), ["a", "b"]);
  assert.deepEqual(ids(toggleChoice(first, "types", vm)), ["a", "b", "c"]);
});
