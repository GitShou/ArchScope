import test from "node:test";
import assert from "node:assert/strict";
import { detail, resourceTier } from "../src/levels.ts";
import { visible } from "../src/views.ts";

const nodes = Object.fromEntries(
  Object.entries({
    v1: "AWS::ApiGateway::RestApi",
    v2: "AWS::ApiGatewayV2::Api",
    classic: "AWS::ElasticLoadBalancing::LoadBalancer",
    alb: "AWS::ElasticLoadBalancingV2::LoadBalancer",
    fn: "AWS::Lambda::Function",
  }).map(([id, type]) => [id, { id, type, logical_id: id }]),
);

test("system level 2 preserves REST/HTTP APIs and both load balancer generations", () => {
  const lines = ["v1", "v2", "classic", "alb"].map((a) => ({
    a,
    b: "fn",
    label: "TRAFFIC",
  }));
  for (const level of [2, 3]) {
    const view = detail({ nodes, lines }, level);
    assert.deepEqual(view.nodes, nodes);
    assert.deepEqual(view.lines, lines);
  }
  for (const { a } of lines) assert.equal(resourceTier(nodes[a].type), 2);
});

test("standalone legacy gateways appear without relying on a neighboring service", () => {
  const ids = (mode) => Object.keys(visible({ nodes }, [], mode, "").nodes);
  assert.deepEqual(ids(2), ["classic", "alb"]);
  assert.deepEqual(ids(3), ["v1", "v2", "fn"]);
  assert.deepEqual(ids(5), ["v1", "v2"]);
});
