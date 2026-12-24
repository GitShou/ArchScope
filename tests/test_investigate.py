import json
from unittest.mock import Mock

import pytest

from archscope.cli import analyze_project
from archscope.cloud import Options
from archscope.investigate import Progress, investigate

base = {
    "ai": True,
    "bedrock_region": "us-east-1",
    "bedrock_model": "fixed",
    "budget_usd": "1",
    "input_rate": "2",
    "output_rate": "4",
    "auto_model": True,
    "haiku": "small",
    "sonnet": "medium",
    "opus": "big",
}


def test_route():
    assert Options(**base).check().model == "medium"
    assert Options(**base, instruction="要約").check().model == "small"
    assert Options(**base, investigation=True).check().model == "big"


@pytest.mark.parametrize(
    "action,reason",
    [("e0", "complete"), ("command", "rejected"), ("cancel", "cancelled"), ("repeat", "rejected")],
)
def test_investigation(tmp_path, action, reason, monkeypatch):
    (tmp_path / "template.yaml").write_text("""Resources:
  Orders:
    Type: AWS::DynamoDB::Table
  Create:
    Type: AWS::Lambda::Function
    Properties:
      Handler: app.handler
      Environment:
        Variables:
          TABLE: !Ref Orders
""")
    (tmp_path / "app.py").write_text("def handler(): unknown.put_item(Item='DO_NOT_SEND')")
    data = analyze_project(tmp_path, None, preview=True)
    opts = Options(**base, investigation=True, instruction="コードの確認 DO_NOT_SEND")
    runtime = opts.check()
    progress = Progress()
    api = Mock()
    api.count_tokens.return_value = {"inputTokens": 10}

    def reply(**kwargs):
        assert "DO_NOT_SEND" not in str(kwargs)
        if action == "cancel":
            progress.cancel.set()
        if api.converse.call_count == 1:
            answer = {"action": "command" if action == "command" else "e0", "proposals": []}
        else:
            assert "explicit_destination" in str(kwargs)
            answer = {
                "action": "e0" if action == "repeat" else "stop",
                "proposals": [
                    {"from": "n0", "to": "n1", "operation": "PutItem", "evidence_ids": ["e0"]}
                ],
            }
        return {
            "usage": {"inputTokens": 10, "outputTokens": 10},
            "output": {"message": {"content": [{"text": json.dumps(answer)}]}},
        }

    api.converse.side_effect = reply
    session = Mock()
    session.return_value.client.return_value = api
    monkeypatch.setattr("boto3.Session", session)
    investigate(data, opts, runtime, tmp_path, progress)
    assert data["investigation"]["reason"] == reason
    assert "DO_NOT_SEND" not in str(data)
    if reason == "complete":
        assert len(data["inferred"]) == 1
        assert data["ai_usage"]["api_attempts"] == 2
        api.count_tokens.assert_not_called()
    else:
        assert not data["inferred"]


def test_extra_observations(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    import botocore.session

    from archscope.investigate import READS, Progress, observe

    opts = SimpleNamespace(account="000000000000", region="us-east-1", profile=None)
    session = Mock()
    monkeypatch.setattr("archscope.investigate.boto3.Session", lambda **kwargs: session)
    api = session.client.return_value
    api.get_caller_identity.return_value = {"Account": opts.account}
    sdk = botocore.session.get_session()
    for kind, field, value, metric in [
        ("AWS::EFS::FileSystem", "NumberOfMountTargets", 2, "mount_targets"),
        ("AWS::RDS::DBCluster", "DBClusterMembers", [{}, {}], "members"),
        ("AWS::ElasticLoadBalancingV2::LoadBalancer", "AvailabilityZones", [{}, {}], "zones"),
        ("AWS::ElastiCache::ReplicationGroup", "MemberClusters", ["x", "y"], "members"),
    ]:
        svc, method, arg, rows = READS[kind]
        from botocore import xform_name

        model = sdk.get_service_model(svc)
        op = model.operation_model(
            next(name for name in model.operation_names if xform_name(name) == method)
        )
        assert (
            arg in op.input_shape.members and field in op.output_shape.members[rows].member.members
        )
        getattr(api, method).return_value = {rows: [{field: value, "Extra": "HIDDEN"}]}
        result = observe(opts, kind, "mock", Progress())
        assert result[metric] == 2 and "HIDDEN" not in str(result)
