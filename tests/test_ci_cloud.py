"""No-network tests for the separate, protected GitLab enrichment job."""

import json
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml
from botocore import UNSIGNED
from botocore.exceptions import EndpointConnectionError

from archscope import ci_cloud as ci

ACCOUNT = "123456789012"
PROFILE = "archscope-review"
ENDPOINT = "https://vpce-0abc1234-demo.bedrock-runtime.us-east-1.vpce.amazonaws.com"
BUCKET = "AWS::S3::Bucket"
GRAPH = {
    "nodes": {"orders": {"type": BUCKET, "physical_name": "PRIVATE_ORDERS"}},
    "candidates": [{"from": "PRIVATE_FN", "to": "PRIVATE_ORDERS", "operation": "PutItem"}],
}
ENV = {
    "GITLAB_CI": "true",
    "CI_PIPELINE_SOURCE": "schedule",
    "CI_COMMIT_REF_PROTECTED": "true",
    "CI_COMMIT_BRANCH": "main",
    "CI_COMMIT_REF_NAME": "main",
    "CI_DEFAULT_BRANCH": "main",
    "CI_COMMIT_TAG": "",
    "CI_MERGE_REQUEST_IID": "",
    "CI_PROJECT_ID": "77",
    "ARCHSCOPE_CI_PROJECT_ID": "77",
    "ARCHSCOPE_CI_MODE": "both",
    "ARCHSCOPE_CI_ACCOUNT": ACCOUNT,
    "ARCHSCOPE_CI_REGION": "us-east-1",
    "ARCHSCOPE_CI_PROFILE": PROFILE,
    "ARCHSCOPE_CI_ROLE_ARN": f"arn:aws:iam::{ACCOUNT}:role/team/ArchScope",
    "ARCHSCOPE_CI_ID_TOKEN": "mock.PRIVATE_JWT.signature",
    "ARCHSCOPE_CI_API_LIMIT": "99",
    "ARCHSCOPE_CI_BEDROCK_ENDPOINT": ENDPOINT,
    "ARCHSCOPE_CI_BEDROCK_MODEL": "demo",
    "ARCHSCOPE_CI_INPUT_RATE": "2",
    "ARCHSCOPE_CI_OUTPUT_RATE": "3",
    "ARCHSCOPE_CI_BUDGET_USD": "0.003272",
}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CI_PROJECT_DIR", str(tmp_path))
    for key in (
        "AWS_PROFILE",
        "AWS_CONFIG_FILE",
        "AWS_SHARED_CREDENTIALS_FILE",
        "AWS_CA_BUNDLE",
        "AWS_DATA_PATH",
    ):
        monkeypatch.setenv(key, "ignored")
    monkeypatch.setenv("AWS_ENDPOINT_URL", "https://ignored.invalid")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "ignored")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "ignored")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "ignored")
    session = Mock()
    monkeypatch.setattr(ci.boto3, "Session", session)
    sts, runtime = Mock(), Mock()
    session.return_value.client.side_effect = lambda kind, **kw: {
        "sts": sts,
        "bedrock-runtime": runtime,
    }[kind]
    sts.assume_role_with_web_identity.return_value = {
        "AssumedRoleUser": {"Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/ArchScope/{PROFILE}"},
        "Credentials": {
            "AccessKeyId": "PRIVATE_KEY",
            "SecretAccessKey": "PRIVATE_SECRET",
            "SessionToken": "PRIVATE_TOKEN",
        },
    }
    runtime.count_tokens.return_value = {"inputTokens": 100}
    runtime.converse.return_value = {
        "output": {"message": {"content": [{"text": '{"proposals":[]}'}]}},
        "usage": {"inputTokens": 100, "outputTokens": 20},
    }
    collect = Mock(
        return_value={
            "account": ACCOUNT,
            "region": "us-east-1",
            "calls": 5,
            "coverage": {BUCKET: "complete"},
            "items": [{"id": "PRIVATE_ORDERS", "type": BUCKET, "properties": {}}],
        }
    )
    monkeypatch.setattr(ci, "collect", collect)
    return SimpleNamespace(
        session=session, assume=sts.assume_role_with_web_identity, runtime=runtime, collect=collect
    )


@pytest.mark.parametrize(
    "key,value,code",
    [
        ("ARCHSCOPE_CI_MODE", "", "CI_CLOUD_DISABLED"),
        ("ARCHSCOPE_CI_MODE", "all", "CI_MODE_INVALID"),
        ("GITLAB_CI", "", "CI_CONTEXT_DENIED"),
        ("CI_PIPELINE_SOURCE", "merge_request_event", "CI_CONTEXT_DENIED"),
        ("CI_MERGE_REQUEST_IID", "44", "CI_CONTEXT_DENIED"),
        ("CI_COMMIT_REF_PROTECTED", "false", "CI_CONTEXT_DENIED"),
        ("CI_COMMIT_BRANCH", "feature", "CI_CONTEXT_DENIED"),
        ("CI_COMMIT_REF_NAME", "feature", "CI_CONTEXT_DENIED"),
        ("CI_DEFAULT_BRANCH", "", "CI_CONTEXT_DENIED"),
        ("CI_COMMIT_TAG", "main", "CI_CONTEXT_DENIED"),
        ("CI_PROJECT_ID", "78", "CI_CONTEXT_DENIED"),
        ("ARCHSCOPE_CI_PROJECT_ID", "", "CI_CONTEXT_DENIED"),
        ("ARCHSCOPE_CI_ID_TOKEN", "", "CI_IDENTITY_INVALID"),
        ("ARCHSCOPE_CI_PROFILE", "default", "CI_IDENTITY_INVALID"),
        ("ARCHSCOPE_CI_ACCOUNT", "000000000000", "CI_IDENTITY_INVALID"),
        ("ARCHSCOPE_CI_ROLE_ARN", "invalid", "CI_IDENTITY_INVALID"),
        ("ARCHSCOPE_CI_API_LIMIT", "1001", "CI_API_LIMIT_INVALID"),
        ("ARCHSCOPE_CI_API_LIMIT", "", "CI_API_LIMIT_INVALID"),
        (
            "ARCHSCOPE_CI_BEDROCK_ENDPOINT",
            "https://bedrock-runtime.us-east-1.amazonaws.com",
            "CI_BEDROCK_INVALID",
        ),
        ("ARCHSCOPE_CI_BEDROCK_ENDPOINT", ENDPOINT + "/other", "CI_BEDROCK_INVALID"),
        ("ARCHSCOPE_CI_REGION", "eu-west-1", "CI_BEDROCK_INVALID"),
        ("ARCHSCOPE_CI_BEDROCK_MODEL", "", "CI_BEDROCK_INVALID"),
        ("ARCHSCOPE_CI_INPUT_RATE", "NaN", "CI_BEDROCK_INVALID"),
        ("ARCHSCOPE_CI_OUTPUT_RATE", "", "CI_BEDROCK_INVALID"),
        ("ARCHSCOPE_CI_BUDGET_USD", "0", "CI_BEDROCK_INVALID"),
    ],
)
def test_rejected_before_any_session(fake, monkeypatch, key, value, code):
    monkeypatch.setenv(key, value)
    assert ci.run(GRAPH)["code"] == code
    fake.session.assert_not_called()
    fake.collect.assert_not_called()


def test_explicit_temporary_sessions_redacted_report_and_untouched_graph(fake):
    graph = deepcopy(GRAPH)
    report = ci.run(graph)
    assert graph == GRAPH
    assert report["status"] == "completed"
    assert report["verify"]["comparison"] == {"present": 1}
    assert Decimal(report["bedrock"]["estimated_usd"]) == Decimal("0.00026")
    assert "PRIVATE_" not in str(report) and ACCOUNT not in str(report)
    assert fake.session.call_count == 4
    for index, call in enumerate(fake.session.call_args_list):
        kwargs = call.kwargs
        assert kwargs["region_name"] == "us-east-1"
        core = kwargs["botocore_session"]
        assert core.get_config_variable("profile") is None
        assert core.get_config_variable("ca_bundle") is None
        assert core.get_config_variable("data_path") == ""
        assert core.get_scoped_config() == {}
        assert core.get_auth_token(signing_name="bedrock") is None
        assert core.get_credentials() is None  # boto3.Session is mocked above
        if index % 2:
            assert kwargs["aws_session_token"] == "PRIVATE_TOKEN"
            assert kwargs["aws_access_key_id"] == "PRIVATE_KEY"
            assert kwargs["aws_secret_access_key"] == "PRIVATE_SECRET"
        else:
            assert "aws_access_key_id" not in kwargs
    verify, ai = fake.assume.call_args_list
    for call in (verify, ai):
        assert call.kwargs["RoleArn"] == ENV["ARCHSCOPE_CI_ROLE_ARN"]
        assert call.kwargs["RoleSessionName"] == PROFILE
        assert call.kwargs["WebIdentityToken"] == ENV["ARCHSCOPE_CI_ID_TOKEN"]
        assert call.kwargs["DurationSeconds"] == 900
    assert verify.kwargs["PolicyArns"] == [{"arn": "arn:aws:iam::aws:policy/ReadOnlyAccess"}]
    assert "Policy" not in verify.kwargs and "PolicyArns" not in ai.kwargs
    rule = json.loads(ai.kwargs["Policy"])["Statement"][0]
    assert rule["Action"] == ["bedrock:CountTokens", "bedrock:InvokeModel"]
    assert rule["Condition"]["StringEquals"]["aws:SourceVpce"] == "vpce-0abc1234"
    fake.collect.assert_called_once_with(
        ACCOUNT, "us-east-1", session=fake.session.return_value, limit=99
    )
    sts1, sts2, api = fake.session.return_value.client.call_args_list
    for sts in (sts1, sts2):
        assert sts.args == ("sts",)
        assert sts.kwargs["endpoint_url"] == "https://sts.us-east-1.amazonaws.com"
        assert sts.kwargs["config"].signature_version is UNSIGNED
    assert api.kwargs["endpoint_url"] == ENDPOINT
    assert "PRIVATE_" not in str(fake.runtime.mock_calls)
    fake.runtime.converse.assert_called_once()


def test_wrong_assumed_role_stops_both(fake):
    fake.assume.return_value["AssumedRoleUser"]["Arn"] = "PRIVATE_WRONG_ACCOUNT"
    assert ci.run(GRAPH) == {"status": "failed", "code": "CI_WEB_IDENTITY_FAILED"}
    fake.collect.assert_not_called()
    fake.runtime.count_tokens.assert_not_called()


def test_inventory_denial_keeps_static_report_and_blocks_paid_followup(fake):
    fake.collect.return_value.update(
        coverage={BUCKET: "denied"}, items=[], failures=[{"reason": "permission_denied"}]
    )
    result = ci.run(GRAPH)
    assert result["code"] == "AWS_PARTIAL"
    assert result["verify"]["comparison"] == {"unknown": 1}
    assert result["verify"]["failures"] == {"permission_denied": 1}
    assert fake.assume.call_count == 1
    fake.runtime.converse.assert_not_called()


def test_private_endpoint_error_and_budget_keep_verification(fake, monkeypatch):
    fake.runtime.count_tokens.side_effect = EndpointConnectionError(endpoint_url=ENDPOINT)
    report = ci.run(GRAPH)
    assert report["code"] == "BEDROCK_ENDPOINT_UNREACHABLE"
    assert ENDPOINT not in str(report) and report["verify"]["status"] == "completed"
    assert fake.runtime.count_tokens.call_count == 1 and fake.session.call_count == 4
    fake.runtime.count_tokens.side_effect = None
    monkeypatch.setenv("ARCHSCOPE_CI_BUDGET_USD", "0.003271")
    assert ci.run(GRAPH)["code"] == "BEDROCK_BUDGET"
    fake.runtime.converse.assert_not_called()


def test_bedrock_only_requires_valid_static_candidates(fake, monkeypatch):
    monkeypatch.setenv("ARCHSCOPE_CI_MODE", "bedrock")
    monkeypatch.delenv("ARCHSCOPE_CI_API_LIMIT")
    assert ci.run({**GRAPH, "metadata": {"partial": True}})["code"] == "CI_STATIC_INCOMPLETE"
    assert ci.run({**GRAPH, "candidates": []})["code"] == "BEDROCK_NO_CANDIDATES"
    assert (
        ci.run({**GRAPH, "candidates": [{"operation": "arbitrary"}]})["code"]
        == "BEDROCK_INVALID_CANDIDATES"
    )
    fake.session.assert_not_called()
    assert ci.run(GRAPH)["status"] == "completed"
    fake.collect.assert_not_called()


def test_command_verification_only_and_restricted_directory(fake, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ARCHSCOPE_CI_MODE", "verify")
    monkeypatch.delenv("ARCHSCOPE_CI_BEDROCK_MODEL")
    assert ci.main(["--repo", str(tmp_path.parent)]) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "CI_STATIC_FAILED"
    fake.session.assert_not_called()
    (tmp_path / "sample.yml").write_text("Resources:\n  Test:\n    Type: AWS::S3::Bucket\n")
    assert ci.main(["--repo", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["verify"]["calls"] == 5
    assert "PRIVATE_" not in captured.out + captured.err
    fake.runtime.count_tokens.assert_not_called()


def test_protected_job_example():
    from pathlib import Path

    job = yaml.safe_load(
        (Path(__file__).parents[1] / "tools/gitlab-cloud.yml").read_text(encoding="utf8")
    )["archscope-cloud"]
    assert job["dependencies"] == [] and not job["cache"]
    assert job["id_tokens"]["ARCHSCOPE_CI_ID_TOKEN"]["aud"] == "sts.amazonaws.com"
    assert len(job["rules"]) == 1 and "CI_COMMIT_REF_PROTECTED" in job["rules"][0]["if"]
    assert "python -I -m archscope.ci_cloud" in job["script"][0]
    assert "artifacts" not in job
