import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import { createRequire } from "node:module";
import { awsPhysical, settingsFor } from "../src/physical.ts";
import { detail } from "../src/levels.ts";

// Load the same TSX layout functions as the browser, using the real ELK router.
const bundle = buildSync({
  entryPoints: [fileURLToPath(new URL("../src/layout.tsx", import.meta.url))],
  bundle: true,
  write: false,
  platform: "node",
  packages: "external",
});
const layout = {};
new Function("exports", "module", "require", bundle.outputFiles[0].text)(
  layout,
  layout,
  createRequire(import.meta.url),
);
const { groups, arrange } = layout.exports;
function graph(types) {
  return {
    nodes: Object.fromEntries(
      Object.entries(types).map(([id, t]) => [
        id,
        { id, logical_id: id, type: "AWS::" + t, state: "true" },
      ]),
    ),
    references: {},
    edges: [],
    code_operations: [],
    diagnostics: [],
  };
}
function ref(g, a, b, path, status = "resolved") {
  g.references[Object.keys(g.references).length] = {
    source_entity: a,
    resolved_target_ids: [b],
    path: "/Properties/" + path,
    status,
  };
}
function edge(g, a, b, kind = "TRAFFIC", status = "confirmed") {
  g.edges.push({ source_id: a, target_id: b, kind, status });
}

test("AWS placement uses hidden network settings and keeps SG and role in the inspector", async () => {
  const g = graph({
    vpc: "EC2::VPC",
    sub: "EC2::Subnet",
    web: "EC2::Instance",
    sg: "EC2::SecurityGroup",
    role: "IAM::Role",
    db: "RDS::DBInstance",
    r: "EC2::Route",
    t: "EC2::RouteTable",
    a: "EC2::SubnetRouteTableAssociation",
    igw: "EC2::InternetGateway",
    s3: "S3::Bucket",
  });
  ref(g, "sub", "vpc", "VpcId");
  g.nodes.sub.expected = { AvailabilityZone: "zone-a" };
  ref(g, "web", "sub", "SubnetId");
  ref(g, "web", "sg", "SecurityGroupIds/0");
  ref(g, "web", "role", "Role");
  ref(g, "a", "sub", "SubnetId");
  ref(g, "a", "t", "RouteTableId");
  ref(g, "r", "t", "RouteTableId");
  ref(g, "r", "igw", "GatewayId");
  g.nodes.r.expected = { DestinationCidrBlock: "0.0.0.0/0" };
  edge(g, "web", "db", "DEPENDENCY");
  edge(g, "web", "sg", "ASSOCIATION");
  edge(g, "sg", "db", "ASSOCIATION");
  edge(g, "web", "s3", "CONFIG_REFERENCE");
  const original = structuredClone(g),
    display = awsPhysical(g),
    paths = groups(display, g);
  assert.deepEqual(Object.keys(display.nodes), ["web", "db", "igw", "s3"]);
  assert.deepEqual(display.edges, []);
  assert.deepEqual(
    settingsFor(g, "web").map((x) => x.id),
    ["sub", "sg", "role"],
  );
  assert.deepEqual(
    paths.web.map((x) => x[0]),
    ["Account", "VPC", "AZ", "Public"],
  );
  assert.deepEqual(
    paths.s3.map((x) => x[0]),
    ["Account"],
  );
  assert.deepEqual(
    Object.keys((await arrange(paths, [], true)).pos).sort(),
    Object.keys(display.nodes).sort(),
  );
  assert.deepEqual(g, original);
  for (const level of [3, 4])
    assert.ok(detail({ nodes: g.nodes, lines: [] }, level).nodes.sg);
});

test("only registered targets complete the ALB route, conditionals survive", () => {
  const g = graph({
    lb: "ElasticLoadBalancingV2::LoadBalancer",
    listener: "ElasticLoadBalancingV2::Listener",
    tg: "ElasticLoadBalancingV2::TargetGroup",
    web: "EC2::Instance",
    other: "EC2::Instance",
    asg: "AutoScaling::AutoScalingGroup",
  });
  edge(g, "lb", "listener");
  edge(g, "listener", "tg", "TRAFFIC", "conditional");
  edge(g, "tg", "other", "DEPENDENCY");
  ref(g, "tg", "web", "Targets/0/Id");
  ref(g, "asg", "tg", "TargetGroupARNs/0");
  ref(g, "tg", "other", "Targets/1/Id", "unresolved");
  const result = awsPhysical(g);
  assert.deepEqual(
    result.edges.map((e) => [e.source_id, e.target_id, e.status, e.via]),
    [
      ["lb", "web", "conditional", ["listener", "tg"]],
      ["lb", "asg", "conditional", ["listener", "tg"]],
    ],
  );
  g.edges[1].status = "inactive";
  assert.equal(awsPhysical(g).edges.length, 0);
});

test("API forwarding stops at the function, preserves data access and ignores cycles", () => {
  const g = graph({
    api: "ApiGatewayV2::Api",
    route: "ApiGatewayV2::Route",
    integration: "ApiGatewayV2::Integration",
    fn: "Lambda::Function",
    db: "DynamoDB::Table",
  });
  edge(g, "api", "route");
  edge(g, "route", "integration");
  edge(g, "integration", "route");
  edge(g, "integration", "fn");
  edge(g, "fn", "db", "DATA_ACCESS");
  assert.deepEqual(
    awsPhysical(g).edges.map((e) => [e.source_id, e.target_id, e.kind]),
    [
      ["api", "fn", "TRAFFIC"],
      ["fn", "db", "DATA_ACCESS"],
    ],
  );
});

test("shared subnets do not duplicate an ALB or place it in one AZ", async () => {
  const g = graph({
    vpc: "EC2::VPC",
    a: "EC2::Subnet",
    b: "EC2::Subnet",
    lb: "ElasticLoadBalancingV2::LoadBalancer",
    web: "EC2::Instance",
  });
  for (const id of ["a", "b"]) {
    ref(g, id, "vpc", "VpcId");
    ref(g, "lb", id, "Subnets/" + (id === "a" ? 0 : 1));
  }
  ref(g, "web", "a", "SubnetId");
  edge(g, "lb", "web");
  const paths = groups(awsPhysical(g), g);
  assert.deepEqual(
    paths.lb.map((x) => x[0]),
    ["Account", "VPC", "Subnets"],
  );
  assert.deepEqual(
    paths.web.map((x) => x[0]),
    ["Account", "VPC", "Subnet"],
  );
  const view = await arrange(paths, [{ a: "lb", b: "web" }], true);
  assert.deepEqual(Object.keys(view.pos).sort(), ["lb", "web"]);
  assert.ok(view.pos.lb.y < view.pos.web.y);
  assert.equal(view.paths.length, 1);
});

test("network-only diagrams retain boundaries without falling back to configuration cards", async () => {
  const g = graph({
    vpc: "EC2::VPC",
    sub: "EC2::Subnet",
    sg: "EC2::SecurityGroup",
  });
  ref(g, "sub", "vpc", "VpcId");
  const view = await arrange(groups(awsPhysical(g), g), [], true);
  assert.deepEqual(view.pos, {});
  assert.deepEqual(
    view.frames.map((f) => f.kind),
    ["Account", "VPC", "Subnet"],
  );
});
