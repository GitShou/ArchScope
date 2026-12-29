import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import { createRequire } from "node:module";
import { physicalView, componentLabel, settingsFor } from "../src/physical.ts";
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
const { groups, arrange, planLayout } = layout.exports;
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
    display = physicalView(g, "aws"),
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
  assert.deepEqual(physicalView(g, "system"), display);
  assert.ok(detail({ nodes: g.nodes, lines: [] }, 4).nodes.sg);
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
  const result = physicalView(g, "aws");
  assert.deepEqual(physicalView(g, "system").edges, result.edges);
  assert.deepEqual(
    result.edges.map((e) => [e.source_id, e.target_id, e.status, e.via]),
    [
      ["lb", "web", "conditional", ["listener", "tg"]],
      ["lb", "asg", "conditional", ["listener", "tg"]],
    ],
  );
  g.edges[1].status = "inactive";
  assert.equal(physicalView(g, "aws").edges.length, 0);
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
    physicalView(g, "aws").edges.map((e) => [e.source_id, e.target_id, e.kind]),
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
  const paths = groups(physicalView(g, "aws"), g);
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
  assert.ok(view.pos.lb.x + 200 < view.pos.web.x);
  assert.equal(view.paths.length, 1);
});

test("both physical views route the main path left to right across subnets", async () => {
  const g = graph({
    vpc: "EC2::VPC",
    public: "EC2::Subnet",
    app: "EC2::Subnet",
    data: "EC2::Subnet",
    lb: "ElasticLoadBalancingV2::LoadBalancer",
    web: "EC2::Instance",
    db: "RDS::DBInstance",
    dbGroup: "RDS::DBSubnetGroup",
  });
  for (const id of ["public", "app", "data"]) ref(g, id, "vpc", "VpcId");
  ref(g, "lb", "public", "Subnets/0");
  ref(g, "web", "app", "SubnetId");
  ref(g, "db", "dbGroup", "DBSubnetGroupName");
  ref(g, "dbGroup", "data", "SubnetIds/0");
  edge(g, "lb", "web");
  edge(g, "web", "db", "DATA_ACCESS");
  for (const scope of ["system", "aws"]) {
    const display = physicalView(g, scope);
    const lines = display.edges.map((e) => ({
      a: e.source_id,
      b: e.target_id,
    }));
    const view = await arrange(groups(display, g), lines, true);
    assert.equal(view.frames.filter((f) => f.kind === "Subnet").length, 3);
    assert.equal(view.paths.length, 2);
    for (const [i, { a, b }] of lines.entries()) {
      assert.ok(view.pos[a].x + 200 < view.pos[b].x);
      assert.ok(view.paths[i][0].x < view.paths[i].at(-1).x);
    }
  }
});

test("explicit physical network selections retain cards, frames and export positions without unrelated empty networks", async () => {
  const g = graph({
    vpc: "EC2::VPC",
    sub: "EC2::Subnet",
    web: "EC2::Instance",
    other: "EC2::VPC",
    spare: "EC2::Subnet",
  });
  ref(g, "sub", "vpc", "VpcId");
  ref(g, "spare", "other", "VpcId");
  ref(g, "web", "sub", "SubnetId");
  for (const ids of [["vpc"], ["sub"], ["web"], ["vpc", "sub", "web"]]) {
    const nodes = Object.fromEntries(ids.map((id) => [id, g.nodes[id]]));
    const types = Object.fromEntries(ids.map((id) => [id, nodes[id].type]));
    const paths = groups({ ...g, nodes }, { ...g, omitEmptyNetworks: true });
    const view = await planLayout(paths, [], null, types, true, 1);
    assert.deepEqual(Object.keys(view.pos).sort(), [...ids].sort());
    assert.deepEqual(
      view.frames.map((f) => f.label),
      ids.length === 1 && ids[0] === "vpc"
        ? ["AWS Account", "vpc"]
        : ["AWS Account", "vpc", "sub"],
    );
  }
});

test("network-only diagrams retain boundaries without falling back to configuration cards", async () => {
  const g = graph({
    vpc: "EC2::VPC",
    sub: "EC2::Subnet",
    sg: "EC2::SecurityGroup",
  });
  ref(g, "sub", "vpc", "VpcId");
  const view = await arrange(groups(physicalView(g, "aws"), g), [], true);
  assert.deepEqual(view.pos, {});
  assert.deepEqual(
    view.frames.map((f) => f.kind),
    ["Account", "VPC", "Subnet"],
  );
});

test("system keeps external and on-premises paths outside AWS without configuration or build steps", async () => {
  const g = graph({
    vpc: "EC2::VPC",
    sub: "EC2::Subnet",
    web: "EC2::Instance",
    sg: "EC2::SecurityGroup",
    policy: "IAM::Policy",
    r: "EC2::RouteTable",
  });
  for (const [id, type] of Object.entries({
    office: "OnPrem::Server::Host",
    partner: "External::Manual::System",
    api: "CI::Endpoint::HTTP",
    db: "CI::Endpoint::DB",
    svc: "CI::Kubernetes::Service",
    pod: "CI::Kubernetes::Deployment",
    code: "CI::Code::Source",
    config: "CI::Code::Config",
    sql: "CI::Endpoint::SQL",
    job: "CI::GitHub::Job",
    secret: "CI::Kubernetes::Secret",
  }))
    g.nodes[id] = { id, type, logical_id: id, state: "true" };
  ref(g, "sub", "vpc", "VpcId");
  ref(g, "web", "sub", "SubnetId");
  edge(g, "office", "web", "TRAFFIC");
  edge(g, "web", "sg", "ASSOCIATION");
  edge(g, "web", "partner", "DEPENDENCY");
  edge(g, "web", "api", "HTTP", "conditional");
  edge(g, "web", "db", "DB");
  edge(g, "api", "svc", "SERVICE_DNS", "conditional");
  edge(g, "svc", "pod", "SELECTOR", "conditional");
  edge(g, "partner", "web", "TRAFFIC", "inactive");
  edge(g, "code", "sql", "SQL");
  const source = structuredClone(g);
  const system = physicalView(g, "system"),
    aws = physicalView(g, "aws");
  assert.deepEqual(Object.keys(aws.nodes), ["web"]);
  assert.deepEqual(aws.edges, []);
  assert.deepEqual(Object.keys(system.nodes), [
    "web",
    "office",
    "partner",
    "api",
    "db",
    "svc",
    "pod",
  ]);
  assert.deepEqual(
    system.edges.map((e) => [e.source_id, e.target_id, e.kind, e.status]),
    [
      ["web", "api", "HTTP", "conditional"],
      ["web", "db", "DB", "confirmed"],
      ["office", "web", "TRAFFIC", "confirmed"],
      ["api", "svc", "SERVICE_DNS", "conditional"],
    ],
  );
  assert.equal(componentLabel(system.nodes.partner), "外部システム");
  assert.equal(componentLabel(system.nodes.db), "DB 接続先");
  const paths = groups(system, g);
  assert.deepEqual(paths.web, groups(aws, g).web);
  for (const id of ["office", "partner", "api", "db"])
    assert.deepEqual(paths[id], []);
  assert.deepEqual(
    paths.svc.map((x) => x[0]),
    ["Kubernetes"],
  );
  const view = await arrange(
    paths,
    system.edges.map((e) => ({ a: e.source_id, b: e.target_id })),
    true,
  );
  assert.equal(view.paths.length, 4);
  assert.ok(view.pos.office.x < view.pos.web.x);
  assert.ok(view.pos.web.x < view.pos.api.x);
  assert.ok(view.pos.api.x < view.pos.svc.x);
  assert.deepEqual(
    Object.keys(view.pos).sort(),
    Object.keys(system.nodes).sort(),
  );
  assert.deepEqual(g, source);
});

test("system physical view does not fall back to settings or invent an AWS frame", async () => {
  const g = graph({ sg: "EC2::SecurityGroup", role: "IAM::Role" });
  assert.deepEqual(physicalView(g, "system").nodes, {});
  g.nodes.erp = {
    id: "erp",
    logical_id: "ERP",
    type: "External::Manual::System",
  };
  const system = physicalView(g, "system");
  assert.deepEqual(Object.keys(system.nodes), ["erp"]);
  const view = await arrange(groups(system, g), [], true);
  assert.deepEqual(view.frames, []);
});
