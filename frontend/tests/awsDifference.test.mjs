import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { buildSync } from "esbuild";
import { consoleIndex, consoleTypes } from "../src/awsConsole.ts";
import { instanceGraph } from "../src/instances.ts";
import { localGraph, sharedSnapshot, renderHtml } from "../src/standalone.ts";
import { project } from "../src/share.ts";

const output = buildSync({
  entryPoints: [
    fileURLToPath(new URL("../src/AwsDifference.tsx", import.meta.url)),
  ],
  bundle: true,
  write: false,
  format: "cjs",
  platform: "node",
  packages: "external",
  jsx: "automatic",
  loader: { ".css": "empty" },
});
const module = { exports: {} };
runInNewContext(output.outputFiles[0].text, {
  module,
  require: createRequire(import.meta.url),
});
const render = (name, graph, target) =>
  renderToStaticMarkup(
    createElement(module.exports[name], {
      graph,
      row: graph.comparison?.[0],
      target,
      openResource: () => {},
    }),
  );
const detail = (g, t) => render("AwsResource", g, t);
const diff = (g, t) => render("AwsDifference", g, t);
const account = "123456789012",
  region = "ap-northeast-1",
  functionType = "AWS::Lambda::Function";
function example(type = functionType, id = "example-private-id") {
  const inventory = {
    account,
    region,
    source: "live",
    timestamp: "2001-02-03T00:00:00Z",
    cached: true,
    coverage: { [type]: "complete" },
    items: [{ type, id, properties: {} }],
    calls: 2,
  };
  return {
    inventory,
    nodes: {
      A: {
        id: "A",
        type,
        logical_id: "ResourceA",
        source: { template: "stack.yaml" },
      },
    },
    edges: [],
    code_operations: [],
    diagnostics: [],
    comparison: [
      { node: "A", id, via: "name", status: "present", changes: {} },
    ],
  };
}
function lookup(graph, target) {
  return consoleIndex(graph, target)(graph.nodes.A.type, graph.comparison[0]);
}

test("only allowlisted resource details in the service manifest produce HTTPS links", () => {
  const manifest = JSON.parse(
    readFileSync(
      new URL("../../src/archscope/services.yaml", import.meta.url),
      "utf8",
    ),
  );
  const arn = (service, suffix) =>
    "arn:aws:" + service + ":" + region + ":" + account + ":" + suffix;
  const cases = {
    "EC2::Instance": "i-12345678",
    "EC2::Volume": "vol-12345678",
    "EC2::SecurityGroup": "sg-12345678",
    "EC2::VPC": "vpc-12345678",
    "EC2::Subnet": "subnet-12345678",
    "EC2::RouteTable": "rtb-12345678",
    "EC2::InternetGateway": "igw-12345678",
    "EC2::NatGateway": "nat-12345678",
    "EC2::VPCEndpoint": "vpce-12345678",
    "ElasticLoadBalancingV2::LoadBalancer": arn(
      "elasticloadbalancing",
      "loadbalancer/app/web/12345678",
    ),
    "ElasticLoadBalancingV2::TargetGroup": arn(
      "elasticloadbalancing",
      "targetgroup/dev/12345678",
    ),
    "RDS::DBInstance": "example",
    "RDS::DBCluster": "example",
    "Lambda::Function": "handler",
    "DynamoDB::Table": "Orders",
    "S3::Bucket": "example-123",
    "IAM::User": "dev+user",
    "IAM::Role": "dev-role",
    "CloudFront::Distribution": "E123ABC",
    "Route53::HostedZone": "/hostedzone/Z123AB",
    "EFS::FileSystem": "fs-12345678",
    "EKS::Cluster": "cluster",
    "ECS::Cluster": arn("ecs", "cluster/app"),
    "ECS::Service": arn("ecs", "service/app/web"),
    "SNS::Topic": arn("sns", "updates.fifo"),
    "SQS::Queue":
      "https://sqs." + region + ".amazonaws.com/" + account + "/queue",
    "Logs::LogGroup": "/aws/lambda/prod",
    "CloudWatch::Alarm": "alarms",
    "CloudWatch::CompositeAlarm": "aggregate",
    "CloudWatch::Dashboard": "overview",
    "StepFunctions::StateMachine": arn("states", "stateMachine:orders"),
    "OpenSearchService::Domain": "search",
    "SSM::Parameter": "/prod/orders/url",
    "SSM::Document": "deploy",
  };
  assert.deepEqual(
    consoleTypes.sort(),
    Object.keys(cases)
      .map((type) => "AWS::" + type)
      .sort(),
  );
  for (const type of consoleTypes) {
    assert.ok(manifest[type], type);
    const g = example(type, cases[type.slice(5)]);
    if (type === "AWS::ECS::Service")
      g.inventory.items[0].parent = arn("ecs", "cluster/app");
    const url = new URL(lookup(g));
    assert.equal(url.protocol, "https:");
    assert.match(url.hostname, /(^|\.)console\.aws\.amazon\.com$/);
    assert.equal(url.username + url.password, "");
    assert.doesNotMatch(url.href, /profile|token|secret/i);
  }
  for (const type of Object.keys(manifest)) {
    if (!consoleTypes.includes(type))
      assert.equal(lookup(example(type)), undefined);
  }
});

test("selected target uses saved observations and suppresses ambiguous, unauthenticated and incomplete rows", () => {
  const first = example(),
    second = example();
  const current = (g) => ({
    inventory: g.inventory,
    comparison: g.comparison,
    account: g.inventory.account,
    region: g.inventory.region,
  });
  second.inventory.region = "eu-west-1";
  second.inventory.account = "111222333444";
  const targets = [current(first), current(second)];
  const g = { ...first, targets };
  assert.match(lookup(g, targets[0]), /ap-northeast-1/);
  assert.equal(lookup(g), undefined);
  assert.equal(lookup(g, targets[1]), undefined);
  const next = { ...second, targets };
  assert.match(detail(next, targets[1]), /111222333444 \/ eu-west-1/);
  assert.doesNotMatch(detail(next, targets[1]), /123456789012/);
  assert.equal(lookup(next, { ...targets[1], account }), undefined);
  assert.equal(lookup(next, { ...targets[1], error: "failed" }), undefined);
  const negative = [
    (g) => delete g.inventory,
    (g) => delete g.inventory.source,
    (g) => (g.inventory.source = "snapshot"),
    (g) => (g.inventory.account = "unknown"),
    (g) => (g.inventory.region = "us-east-1.example.net"),
    (g) => (g.inventory.region = "us-gov-east-1"),
    (g) => (g.inventory.coverage[functionType] = "conflicting_items"),
    (g) => (g.inventory.items = []),
    (g) => g.inventory.items.push(g.inventory.items[0]),
    (g) =>
      (g.inventory.items[0].arn =
        "arn:aws:lambda:eu-west-1:123456789012:function:example-private-id"),
    (g) =>
      (g.inventory.items[0].arn =
        "arn:aws:lambda:ap-northeast-1:111222333444:function:example-private-id"),
    (g) => (g.comparison[0].via = "tag"),
    (g) => (g.comparison[0].status = "unknown"),
    (g) => (g.comparison[0].status = "not_found"),
    (g) => g.comparison.push(g.comparison[0]),
  ];
  for (const change of negative) {
    const g = example();
    change(g);
    assert.equal(lookup(g), undefined, String(change));
    assert.doesNotMatch(detail(g), /<a /);
  }
});

test("RDS distinguishes cluster and instance; IAM and Route53 are global; ARNs and path segments are constrained", () => {
  assert.match(
    lookup(example("AWS::RDS::DBCluster", "orders")),
    /is-cluster=true$/,
  );
  assert.match(
    lookup(example("AWS::RDS::DBInstance", "orders")),
    /is-cluster=false$/,
  );
  assert.match(
    lookup(example("AWS::IAM::User", "a+b@example.com")),
    /users\/details\/a%2Bb%40example.com$/,
  );
  assert.match(
    lookup(example("AWS::Route53::HostedZone", "/hostedzone/Z123ABC")),
    /ListRecordSets\/Z123ABC$/,
  );
  assert.match(
    lookup(
      example(
        "AWS::StepFunctions::StateMachine",
        "arn:aws:states:ap-northeast-1:123456789012:stateMachine:Orders",
      ),
    ),
    /arn%3Aaws%3Astates/,
  );
  assert.equal(
    lookup(
      example(
        "AWS::StepFunctions::StateMachine",
        "arn:aws:states:ap-northeast-1:111222333444:stateMachine:Orders",
      ),
    ),
    undefined,
  );
  for (const id of [
    "../../other",
    "//example.org",
    "https://example.org/",
    "?redirect=x",
    "#section",
    "a\n",
    "%2e%2e",
    "a/./b",
    "a//b",
  ]) {
    assert.equal(lookup(example("AWS::SSM::Parameter", id)), undefined, id);
  }
  const unsupported = detail(example("AWS::SSM::Association", "show-this-id"));
  assert.match(unsupported, /show-this-id/);
  assert.doesNotMatch(unsupported, /href=/);
});

test("Plan blocks and materialized instances link independently and never export AWS IDs or account links", () => {
  const g = example();
  const members = ["app-a", "app-b", "app-c"];
  g.nodes.A.tf_instances = members.map((id, index) => ({ id, index }));
  g.inventory.items = members.map((id) => ({
    id,
    type: functionType,
    properties: {},
  }));
  g.comparison = [
    {
      node: "A",
      via: "plan_instances",
      status: "unknown",
      changes: {},
      instances: members.map((id, index) => ({
        id,
        tf_instance_id: id,
        via: "plan",
        status: ["changed", "present", "unknown"][index],
        changes: {},
      })),
    },
  ];
  const result = detail(g);
  assert.equal(result.match(/noopener noreferrer/g)?.length, 2);
  assert.equal(result.match(/target="_blank"/g)?.length, 2);
  assert.equal(result.match(/referrerPolicy="no-referrer"/gi)?.length, 2);
  const expanded = instanceGraph(g);
  assert.equal((diff(expanded).match(/AWS コンソールで開く/g) ?? []).length, 2);
  assert.match(detail(expanded), /functions\/app-a/);
  assert.doesNotMatch(detail(expanded), /functions\/app-b/);
  const offline = localGraph(g);
  // Materialized identifiers are opaque hashes in real results.
  assert.doesNotMatch(
    JSON.stringify(offline),
    /console\.aws|123456789012|inventory|"id":"app-a","via"/,
  );
  assert.equal(detail(offline), "");
  for (const level of ["team", "external", "public"]) {
    const shared = sharedSnapshot(
      project(Object.values(g.nodes), [], level),
      false,
    );
    assert.doesNotMatch(
      renderHtml(shared, "script", "css"),
      /console\.aws|123456789012|app-a|inventory/,
    );
  }
});

test("paired diagram keeps actual changes, partial coverage, related resources and unmanaged candidates distinct", () => {
  const g = example();
  const row = g.comparison[0];
  row.status = "changed";
  row.changes = { Timeout: { design: 30, actual: 120 } };
  g.inventory.relations = [
    {
      source_type: functionType,
      source_id: row.id,
      relation: "subnet",
      target_type: "AWS::EC2::Subnet",
      target_id: "subnet-12345678",
    },
  ];
  g.inventory.coverage["AWS::EC2::Subnet"] = "partial";
  g.inventory.unmanaged_candidates = [
    { type: "AWS::EC2::Subnet", id: "subnet-12345678" },
  ];
  const html = diff(g);
  for (const label of [
    "ResourceA",
    "設定変更 1",
    "30",
    "120",
    "管理外候補 1",
    "subnet-12345678",
    "取得日時",
    "partial",
    "リソース間の関係",
  ])
    assert.ok(html.includes(label), label);
  assert.equal(html.match(/AWS コンソールで開く/g)?.length, 1);
  assert.equal(diff(localGraph(g)), "");
});
