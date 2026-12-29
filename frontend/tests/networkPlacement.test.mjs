import test from "node:test";
import assert from "node:assert/strict";
import { classifier, inspect } from "./groupBenchmark.mjs";

const groups = classifier();

test("non-aggregated placement reads edges a bounded number of times", () => {
  const small = inspect(groups, 500);
  const large = inspect(groups, 1000);
  assert.ok(large.reads <= 20000);
  assert.ok(large.fields <= 6 * large.edges);
  assert.ok(large.reads <= 2.5 * small.reads);
  assert.ok(large.fields <= 2.5 * small.fields);
});

function network() {
  const nodes = {},
    references = {},
    edges = [];
  for (const [id, type] of Object.entries({
    v: "VPC",
    other: "VPC",
    sub: "Subnet",
    b: "Subnet",
    nic: "Instance",
    route: "Route",
    table: "RouteTable",
    link: "SubnetRouteTableAssociation",
    gateway: "InternetGateway",
    attachment: "VPCGatewayAttachment",
    nat: "NatGateway",
  }))
    nodes[id] = {
      id,
      state: "true",
      type: "AWS::EC2::" + type,
      logical_id: id,
    };
  nodes.route.expected = { DestinationCidrBlock: "0.0.0.0/0" };
  nodes.sub.expected = { AvailabilityZone: "eu-west-1a" };
  function ref(source_entity, target, path = "Ref", status = "resolved") {
    references[Object.keys(references).length] = {
      source_entity,
      resolved_target_ids: [target],
      path: "/Properties/" + path,
      status,
    };
  }
  ref("sub", "v", "VpcId");
  ref("b", "v", "vpc_id");
  ref("link", "sub", "SubnetId");
  ref("link", "table");
  ref("route", "table");
  ref("route", "gateway");
  ref("attachment", "gateway");
  ref("attachment", "v");
  function edge(
    source_id,
    target_id,
    kind = "ASSOCIATION",
    status = "confirmed",
  ) {
    edges.push({ source_id, target_id, kind, status });
  }
  edge("nic", "sub");
  edge("nic", "b", "ASSOCIATION", "conditional");
  edge("b", "nic");
  edge("v", "nic", "CONTAINS");
  edge("nic", "other", "CONTAINS");
  edge("other", "nic", "CONTAINS", "inactive");
  const placement = { nodes, references, edges, omitEmptyNetworks: true };
  const g = {
    nodes: { nic: nodes.nic, gateway: nodes.gateway },
    references,
    edges: [],
  };
  return { edge, ref, g, placement, nodes };
}

test("hidden placement evidence keeps direction, duplicates and uncertainty", () => {
  const { g, placement, ref, edge, nodes } = network();
  const account = ["Account", "AWS Account"],
    vpc = ["VPC", "v", "v"],
    az = ["AZ", "eu-west-1a"];
  assert.deepEqual(groups(g, placement), {
    nic: [account, vpc, az, ["Public", "sub", "sub"]],
    gateway: [account, vpc],
  });
  ref("route", "table");
  ref("link", "sub", "subnet_id");
  assert.equal(groups(g, placement).nic.at(-1)[0], "Public");
  ref("route", "nat");
  assert.equal(groups(g, placement).nic.at(-1)[0], "Subnet");
  nodes.gateway.state = "false";
  assert.equal(groups(g, placement).nic.at(-1)[0], "Private");
  ref("link", "table");
  assert.equal(groups(g, placement).nic.at(-1)[0], "Subnet");
  edge("nic", "b");
  assert.deepEqual(groups(g, placement).nic.at(-1), [
    "Subnets",
    "b / sub",
    '["b","sub"]',
  ]);
  edge("other", "nic", "CONTAINS");
  assert.deepEqual(groups(g, placement).nic, [account]);
});

test("configuration placement accepts containment but not physical-only associations", () => {
  const { placement, g } = network();
  assert.deepEqual(groups(placement).nic, [
    ["Account", "AWS Account"],
    ["Region", "Region"],
    ["VPC", "v", "v"],
  ]);
  assert.deepEqual(groups(g).nic, [
    ["Account", "AWS Account"],
    ["Region", "Region"],
  ]);
});
