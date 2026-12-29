import test from "node:test";
import assert from "node:assert/strict";
import {
  chooseCandidates,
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

test("select and clear all matching candidates across pages, preserving other conditions", () => {
  const current = { ...noFilter, query: "Web", types: [vm], ids: ["d"] };
  const found = Array.from({ length: 213 }, (_, i) => String(i));
  const all = chooseCandidates(current, "ids", found, true);
  assert.equal(all.ids.length, 214);
  assert.deepEqual(chooseCandidates(all, "ids", found, true), all);
  assert.deepEqual(chooseCandidates(all, "ids", found, false), current);
  const types = chooseCandidates(
    noFilter,
    "types",
    [vm, sg, "CI::Endpoint::HTTP"],
    true,
  );
  assert.deepEqual(ids(toggleChoice(types, "types", sg)), ["a", "b", "d"]);
  assert.deepEqual(
    chooseCandidates(types, "types", types.types, false),
    noFilter,
  );
});
test("service visibility excludes all its types and combines with names, types and search", () => {
  const key = "excludedServices";
  const services = typeCounts(nodes, true).map(([name]) => name);
  assert.equal(new Map(typeCounts(nodes, true)).get("EC2"), 3);
  const one = toggleChoice(noFilter, key, "EC2");
  assert.deepEqual(ids(one), ["d"]);
  assert.deepEqual(ids({ ...one, types: [sg], query: "Web" }), []);
  const empty = chooseCandidates(one, key, services, false);
  assert.deepEqual(ids(empty), []);
  const selected = chooseCandidates(empty, key, ["EC2"], true);
  assert.deepEqual(ids(selected), ["a", "b", "c"]);
  assert.deepEqual(
    ids(chooseCandidates(selected, key, services, true)),
    ids(noFilter),
  );
  assert.deepEqual(ids({ ...selected, ids: ["b", "c"], query: "back" }), ["b"]);
});

test("diagram checks hide all matching services and clearing preserves other selections", () => {
  const key = "excludedServices";
  const current = {
    ...noFilter,
    ids: ["a"],
    types: [sg],
    excludedServices: ["Lambda"],
  };
  const all = chooseCandidates(current, key, ["EC2", "S3"], true, false);
  assert.deepEqual(all.excludedServices, ["Lambda", "EC2", "S3"]);
  assert.deepEqual(
    chooseCandidates(all, key, ["EC2", "S3"], false, false),
    current,
  );
  assert.deepEqual(
    toggleChoice(current, key, "EC2"),
    chooseCandidates(current, key, ["EC2"], true, false),
  );
});

test("diagram service candidates count summary and folded cards without hidden members", () => {
  const drawn = [
    { ...nodes[0], type: "Summary::Lambda::処理" },
    { ...nodes[1], type: "Manual::Group", groupedTypes: [vm, sg] },
    { ...nodes[2], type: "AWS::Lambda::Function" },
  ];
  const counts = new Map(typeCounts(drawn, true, false));
  assert.equal(counts.get("Lambda"), 2);
  assert.equal(counts.get("Manual::Group"), 1);
  assert.equal(counts.has("EC2"), false);
  assert.equal(new Map(typeCounts(drawn, true)).get("EC2"), 2);
});
