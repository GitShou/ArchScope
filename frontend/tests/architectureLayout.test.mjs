import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import { physicalView } from "../src/physical.ts";
import { positioner } from "../src/relations.ts";
import { quality, layered } from "../src/levels.ts";
import { bundleRoutes } from "../src/bundles.ts";

const script = buildSync({
  entryPoints: [fileURLToPath(new URL("../src/layout.tsx", import.meta.url))],
  bundle: true,
  write: false,
  platform: "node",
  packages: "external",
}).outputFiles[0].text;
const layout = {};
new Function("exports", "module", "require", script)(
  layout,
  layout,
  createRequire(import.meta.url),
);
const { groups, planLayout, nameRows } = layout.exports;
const edge = (a, b, kind = "TRAFFIC") => ({ a, b, kind, label: kind });
function check(result, links, ids) {
  assert.deepEqual(Object.keys(result.pos).sort(), [...ids].sort());
  const positions = Object.values(result.pos);
  for (const [idx, p] of positions.entries()) {
    assert.ok(
      p.x >= 0 &&
        p.y >= 0 &&
        p.x + 200 <= result.w - 20 &&
        p.y + 86 <= result.h - 20,
    );
    for (const other of positions.slice(idx + 1))
      assert.ok(
        Math.abs(other.x - p.x) >= 200 || Math.abs(other.y - p.y) >= 86,
        "cards overlap",
      );
  }
  assert.equal(result.paths.length, links.length);
  for (const [index, line] of links.entries()) {
    const path = result.paths[index];
    const on = (id, p) => {
      const origin = result.pos[id];
      return (
        p.x >= origin.x &&
        p.x <= origin.x + 200 &&
        p.y >= origin.y &&
        p.y <= origin.y + 86
      );
    };
    assert.ok(on(line.a, path[0]) && on(line.b, path.at(-1)), "arrow reversed");
    path.slice(1).forEach((b, i) => {
      const a = path[i];
      assert.ok(a.x === b.x || a.y === b.y);
      for (const p of positions)
        assert.ok(
          Math.max(a.x, b.x) <= p.x ||
            Math.min(a.x, b.x) >= p.x + 200 ||
            Math.max(a.y, b.y) <= p.y ||
            Math.min(a.y, b.y) >= p.y + 86,
          "route through a card",
        );
    });
  }
}
function zones() {
  const g = {
    nodes: {},
    cfn: { site: {} },
    stackGroups: true,
    edges: [],
    references: {},
    code_operations: [],
  };
  function add(id, t, stack) {
    const n = {
      id,
      logical_id: id,
      type: "AWS::" + t,
      stack_id: stack,
      state: "true",
    };
    g.nodes[id] = n;
    return n;
  }
  function ref(source_entity, target, key) {
    g.references[Object.keys(g.references).length] = {
      source_entity,
      resolved_target_ids: [target],
      status: "resolved",
      path: "/Properties/" + key,
    };
  }
  add("v", "EC2::VPC");
  add("lb", "ElasticLoadBalancingV2::LoadBalancer", "site/lb");
  for (const [i, az] of ["b", "a"].entries()) {
    for (const tier of ["app", "db"]) {
      const subnet = tier + "Subnet" + az;
      add(subnet, "EC2::Subnet").expected = {
        AvailabilityZone: "us-east-1" + az,
      };
      ref(subnet, "v", "VpcId");
      add(
        tier + az,
        tier === "app" ? "EC2::Instance" : "RDS::DBInstance",
        "site/" + tier,
      );
      ref(tier + az, subnet, "SubnetId");
      if (tier === "app") ref("lb", subnet, "Subnets/" + i);
    }
  }
  const view = physicalView(g, "aws");
  const links = ["a", "b"].flatMap((z) => [
    edge("lb", "app" + z),
    edge("app" + z, "db" + z, "DATA_ACCESS"),
  ]);
  const types = Object.fromEntries(
    Object.entries(view.nodes).map(([k, v]) => [k, v.type]),
  );
  return { paths: groups(view, g), types, links };
}
test("one VPC across nested stacks; AZs share tier positions, widths and order", async () => {
  const { paths, types, links } = zones();
  const view = await planLayout(paths, links, null, types, true, 0);
  check(view, links, Object.keys(types));
  const zonesInView = view.frames.filter((f) => f.kind === "AZ");
  assert.equal(view.frames.filter((f) => f.kind === "VPC").length, 1);
  assert.equal(view.frames.filter((f) => f.kind === "Subnets").length, 1);
  assert.ok(view.frames.some((f) => f.kind === "Stack"));
  assert.equal(zonesInView.length, 2);
  const [a, b] = zonesInView.sort((a, b) => a.y - b.y);
  assert.equal(a.label, "us-east-1a");
  assert.ok(a.y + a.h <= b.y);
  assert.deepEqual([a.x, a.w, a.h], [b.x, b.w, b.h]);
  assert.equal(view.pos.appa.x, view.pos.appb.x);
  assert.equal(view.pos.dba.x, view.pos.dbb.x);
  for (const { a, b } of links) assert.ok(view.pos[a].x < view.pos[b].x);
  const reversed = Object.fromEntries(Object.entries(paths).reverse());
  assert.deepEqual(
    await planLayout(reversed, links, null, types, true, 1),
    view,
  );
});
test("data flow and role views choose their own headings, preserving an opposing dependency", async () => {
  const types = {
    work: "AWS::Lambda::Function",
    store: "AWS::DynamoDB::Table",
    role: "AWS::IAM::Role",
    pol: "AWS::IAM::Policy",
  };
  const paths = Object.fromEntries(Object.keys(types).map((id) => [id, []]));
  const links = [
    edge("work", "store", "DATA_ACCESS"),
    { ...edge("store", "work", "DATA_ACCESS"), conditional: true },
    edge("store", "work", "DEPENDENCY"),
    edge("work", "role", "ROLE"),
    edge("role", "pol", "DEPENDENCY"),
  ];
  const data = await planLayout(paths, links, null, types, false, 4);
  const iam = await planLayout(paths, links, null, types, false, 6);
  for (const view of [data, iam]) check(view, links, Object.keys(types));
  assert.ok(data.pos.work.x < data.pos.store.x);
  assert.ok(iam.pos.work.x < iam.pos.role.x && iam.pos.role.x < iam.pos.pol.x);
  assert.notDeepEqual(
    data.frames.map((f) => f.label),
    iam.frames.map((f) => f.label),
  );
});
test("two-line names preserve Japanese and identifiers with a distinguishing suffix", () => {
  for (const name of [
    "prod-application-processor-inbound",
    "商品検索サービスデータ集計用ワーカー東京",
  ]) {
    const rows = nameRows(name);
    assert.equal(rows.length, 2);
    assert.equal(rows.join(""), name);
  }
  assert.match(nameRows("東京".repeat(60) + "-blue").join(""), /….*-blue$/);
  assert.deepEqual(nameRows("短名"), ["短名"]);
});
test("edge captions avoid frame headings and earlier captions near the canvas edge", () => {
  const frames = [{ x: 0, y: 0, w: 300, h: 150, kind: "VPC", label: "title" }];
  const place = positioner([], 300, 145, frames);
  const path = [
    { x: 52, y: 20 },
    { x: 166, y: 20 },
  ];
  const labels = Array.from({ length: 4 }, () =>
    place(path, "long_name_example"),
  );
  for (const [i, p] of labels.entries()) {
    assert.ok(p.y >= 48 && p.y <= 139);
    for (const other of labels.slice(i + 1))
      assert.ok(Math.abs(p.y - other.y) >= 22);
  }
  assert.ok(positioner([], 180, 80)(path, "甲".repeat(30)).textLength < 180);
});
test("common arrows never mix same-label edges of different relation kinds", () => {
  const lines = ["DEPENDENCY", "DEPENDENCY", "ASSOCIATION", "ASSOCIATION"].map(
    (kind, i) => ({ ...edge(String(i), "db", kind), label: "ref" }),
  );
  const pos = Object.fromEntries(
    lines.map(({ a }, i) => [a, { x: 0, y: i * 136 }]),
  );
  const { branches } = bundleRoutes(
    {
      pos: { ...pos, db: { x: 460, y: 180 } },
      paths: lines.map(() => []),
      frames: [],
    },
    lines,
  );
  assert.deepEqual(
    Array.from(branches.values()).flatMap((b) =>
      b.trunk ? [b.trunk.count] : [],
    ),
    [2, 2],
  );
});

test("large diagrams keep bundling without traversing unrelated paths", () => {
  const lines = ["a", "b", "c"].map((id) => edge(id, "db"));
  const pos = {
    a: { x: 0, y: 0 },
    b: { x: 0, y: 136 },
    c: { x: 0, y: 272 },
    db: { x: 460, y: 136 },
  };
  const paths = lines.map(() => []);
  for (let i = lines.length; i <= 500; i++) {
    lines.push(edge("db", "db"));
    paths.push({
      slice() {
        assert.fail("unexpected path scan");
      },
    });
  }
  const { branches } = bundleRoutes({ pos, paths, frames: [] }, lines);
  assert.equal(branches.size, 3);
});

test("rerouting long links reduces crossings without moving the tiered cards", async () => {
  const columns = { a: 0, b: 0, c: 0, d: 1, e: 1, f: 1, g: 2, h: 2, i: 2 };
  const links = ["ad", "ai", "be", "cf", "cg", "dg"].map(([a, b]) =>
    edge(a, b),
  );
  const ids = Object.keys(columns);
  const paths = Object.fromEntries(ids.map((id) => [id, []]));
  const types = Object.fromEntries(
    ids.map((id) => [id, "AWS::Lambda::Function"]),
  );
  const baseline = layered(columns, links);
  const result = await planLayout(paths, links, columns, types, false, 0);
  const count = (layout) => Math.floor(quality(layout.paths) / 1e6);
  assert.ok(count(result) < count(baseline));
  assert.deepEqual(result.pos, baseline.pos);
  check(result, links, ids);
});

test("a distant free strip wins over a caption on top of a card", () => {
  const cards = Array.from({ length: 5 }, (_, i) => ({ x: 0, y: i * 87 }));
  const place = positioner(cards, 200, 485);
  const label = place(
    [
      { x: 60, y: 150 },
      { x: 180, y: 150 },
    ],
    "関連",
  );
  assert.ok(label.y >= 450 && label.y <= 479);
});
