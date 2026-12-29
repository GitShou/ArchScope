"""The same directed chains used by the physical view drive saved diagram reassignment."""

import json
from pathlib import Path

import pytest

from archscope.diagram_transfer import identities

RELAY_CASES = json.loads(
    (Path(__file__).parents[1] / "frontend/tests/physicalRelays.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("relay", RELAY_CASES["types"])
@pytest.mark.parametrize("case", RELAY_CASES["cases"])
def test_remote_traffic_change_propagates_only_along_the_directed_path(relay, case):
    def evidence(endpoint):
        nodes = {
            "from": {"type": "AWS::ElasticLoadBalancingV2::LoadBalancer"},
            "via": {"type": relay},
            "to": {"type": "AWS::Lambda::Function"},
            "new": {"type": "AWS::Lambda::Function"},
        }
        a, b = case["incoming"]
        c, d = (endpoint if key == "to" else key for key in case["outgoing"])
        edges = [
            {"source_id": a, "target_id": b, "kind": "TRAFFIC", "status": "confirmed"},
            {"source_id": c, "target_id": d, "kind": case["kind"], "status": case["status"]},
        ]
        return identities({"nodes": nodes, "edges": edges})["from"]["relations"]

    # The edge touching "from" is unchanged. A downstream (or upstream)
    # replacement must still invalidate the opposite end of the forwarding path.
    assert (evidence("to") != evidence("new")) is (case["path"] is not None)
