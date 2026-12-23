import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from archscope.cli import analyze_project
from archscope.cloud import Options, execute
from archscope.investigate import Progress


def test_diagram_example():
    base = Path(__file__).resolve().parents[1] / "examples" / "priority-s"
    data = analyze_project(base, None)
    assert len(data["nodes"]) == 22
    assert [o["operation"] for o in data["code_operations"]] == ["PutObject"]
    assert {n.get("expected", {}).get("AvailabilityZone") for n in data["nodes"].values()} == {
        None,
        "ap-northeast-1a",
        "ap-northeast-1c",
    }
    assert any(n.get("expected", {}).get("Port") == 443 for n in data["nodes"].values())


@pytest.mark.parametrize("limit,reason", [(4, "complete"), (3, "api_limit")])
def test_scoped_observe(limit, reason, monkeypatch):
    opts = Options(
        mode="verify",
        account="111111111111",
        region="us-east-1",
        mapping={"n": "i-123"},
        limit=limit,
        ai=True,
        bedrock_region="us-east-1",
        bedrock_model="demo",
        input_rate="1",
        output_rate="1",
        budget_usd="1",
        investigation=True,
    )
    kind = "AWS::EC2::Instance"
    data = {"nodes": {"n": {"type": kind}}, "candidates": [], "diagnostics": []}
    snap = {
        "calls": 2,
        "coverage": {kind: "complete"},
        "items": [{"id": "i-123", "type": kind, "properties": {}}],
    }
    monkeypatch.setattr("archscope.cloud.collect", Mock(return_value=snap))
    api = Mock()
    api.get_caller_identity.return_value = {"Account": opts.account}
    api.describe_instances.return_value = {
        "Reservations": [{"Instances": [{"SecurityGroups": [{"GroupId": "PRIVATE"}]}]}]
    }
    api.count_tokens.return_value = {"inputTokens": 100}

    def respond(**kw):
        assert "i-123" not in str(kw) and "PRIVATE" not in str(kw)
        decision = {"action": "a0" if api.converse.call_count == 1 else "stop", "proposals": []}
        return {
            "usage": {"inputTokens": 100, "outputTokens": 10},
            "output": {"message": {"content": [{"text": json.dumps(decision)}]}},
        }

    api.converse.side_effect = respond
    session = Mock()
    session.return_value.client.return_value = api
    monkeypatch.setattr("boto3.Session", session)
    execute(data, opts, opts.check(), None, Progress())
    assert data["investigation"]["reason"] == reason
    assert "PRIVATE" not in str(data)
    if limit == 4:
        api.describe_instances.assert_called_once_with(InstanceIds=["i-123"])
        assert snap["calls"] == 4
        assert data["investigation"]["history"][0]["result"]["security_groups"] == 1
    else:
        session.assert_not_called()
