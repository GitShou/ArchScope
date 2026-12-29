import test from "node:test";
import assert from "node:assert/strict";
import { physicalView } from "../src/physical.ts";
import relayTypes from "../../src/archscope/physical_relays.json" with { type: "json" };
import relays from "./physicalRelays.json" with { type: "json" };

test("the forwarding types match the independent path examples exactly", () => {
  assert.deepEqual(Object.values(relayTypes).sort(), [...relays.types].sort());
});

for (const type of relays.types) {
  test("physical forwarding matches saved diagram evidence for " + type, () => {
    const make = (id, type) => ({ id, logical_id: id, type, state: "true" });
    const nodes = {
      from: make("from", "AWS::ElasticLoadBalancingV2::LoadBalancer"),
      via: make("via", type),
      to: make("to", "AWS::Lambda::Function"),
    };
    for (const { incoming, outgoing, kind, status, path } of relays.cases) {
      const edges = [
        {
          source_id: incoming[0],
          target_id: incoming[1],
          kind: "TRAFFIC",
          status: "confirmed",
        },
        { source_id: outgoing[0], target_id: outgoing[1], kind, status },
      ];
      for (const scope of ["system", "aws"]) {
        const view = physicalView({ nodes, edges, code_operations: [] }, scope);
        assert.deepEqual(Object.keys(view.nodes), ["from", "to"]);
        assert.deepEqual(
          view.edges.map((e) => [e.source_id, e.target_id, e.via, e.status]),
          path ? [[...path, ["via"], status]] : [],
        );
      }
    }
  });
}
