"""Explicit connections for ordinary CLI runs. Never launch an SDK or another process."""

import json
from unittest.mock import Mock

import pytest

from archscope import cli, providers
from archscope.bedrock import Runtime
from archscope.connections import NAMES, available, environment, provider_name

REGION = "eu-west-1"
AWS = ["--aws-account", "111111111111", "--region", REGION]
PRICES = ["--input-rate", "1", "--output-rate", "2", "--budget-usd", "1"]
PRIVATE = f"https://vpce-demo.bedrock-runtime.{REGION}.vpce.amazonaws.com"
STANDARD = f"https://bedrock-runtime.{REGION}.amazonaws.com"
BEDROCK = [
    "--provider",
    "bedrock",
    "--bedrock-profile",
    "inference",
    "--bedrock-region",
    REGION,
    "--bedrock-model",
    "demo",
    "--bedrock-endpoint",
    PRIVATE,
    *PRICES,
]


@pytest.fixture
def args(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("AWS_PROFILE", "ambient")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "ambient")
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", STANDARD)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    for name in ("boto3.Session", "http.client.HTTPSConnection", "subprocess.Popen"):
        monkeypatch.setattr(name, Mock(side_effect=AssertionError("unexpected connection")))
    root = tmp_path / "input"
    root.mkdir()
    (root / "app.yaml").write_text("""Resources:
  Orders:
    Type: AWS::DynamoDB::Table
  Store:
    Type: AWS::Lambda::Function
    Properties:
      Handler: app.handler
      Environment:
        Variables:
          TABLE: !Ref Orders
""")
    (root / "app.py").write_text("def handler(): unknown.put_item(Item='test')")
    return ["generate", "--repo", str(root), "--output", str(tmp_path)]


def test_no_implicit_provider(args, capsys, monkeypatch):
    assert available(environment()) == NAMES
    assert provider_name("", environment()) == ""
    assert cli.main([*args, "--preview"]) == 0
    assert json.loads(capsys.readouterr().out)["provider"] == ""
    assert cli.main([*args, "--check-provider"]) == 2
    assert cli.main([*args, "--ai", "assist"]) == 2
    monkeypatch.setattr(cli, "select", Mock(side_effect=AssertionError("implicit AI")))
    assert cli.main([*args, "--provider", "codex"]) == 0


@pytest.mark.parametrize("locked,blocked", [("company", "codex"), ("personal", "bedrock")])
def test_management_restriction_is_not_overridden(args, monkeypatch, locked, blocked):
    monkeypatch.setenv("ARCHSCOPE_ENVIRONMENT", locked)
    assert cli.main([*args, "--provider", blocked, "--preview"]) == 2
    assert cli.main([*args, "--environment", "unified", "--preview"]) == 2


def test_legacy_company_keeps_its_defaults(args, monkeypatch):
    probes = []

    def probe(runtime):
        probes.append((runtime.url, runtime.model))
        return "ok"

    monkeypatch.setattr(Runtime, "probe", probe)
    assert cli.main([*args, "--environment", "company", "--check-provider", *PRICES]) == 0
    assert probes == [(STANDARD, "ambient")]


@pytest.mark.parametrize(
    "missing",
    [
        "--bedrock-profile",
        "--bedrock-region",
        "--bedrock-endpoint",
        "--bedrock-model",
        "--input-rate",
        "--output-rate",
        "--budget-usd",
    ],
)
def test_incomplete_bedrock_does_not_use_environment(args, missing):
    options = BEDROCK.copy()
    index = options.index(missing)
    del options[index : index + 2]
    assert cli.main([*args, *options, "--check-provider"]) == 2
    assert cli.main([*args, *options, "--ai", "assist"]) == 2


@pytest.mark.parametrize("endpoint,expected", [("standard", STANDARD), (PRIVATE, PRIVATE)])
def test_only_the_requested_bedrock_endpoint_is_probed(args, monkeypatch, endpoint, expected):
    calls = []

    def probe(runtime):
        calls.append((runtime.url, runtime.region, runtime.profile, runtime.model))
        raise ConnectionError("synthetic")

    monkeypatch.setattr(Runtime, "probe", probe)
    options = [*BEDROCK, "--bedrock-endpoint", endpoint]
    assert cli.main([*args, *options, "--check-provider"]) == 1
    assert calls == [(expected, REGION, "inference", "demo")]


@pytest.mark.parametrize("profile", [None, "", " ", "a/b", "AKIA" + "A" * 16])
def test_invalid_aws_profile_stops_before_ai_and_inventory(args, profile, monkeypatch):
    monkeypatch.setattr(cli, "enrich", Mock(side_effect=AssertionError("unexpected inference")))
    extra = ["--profile", profile] if profile is not None else []
    assert cli.main([*args, *AWS, *extra, "--ai", "assist", "--provider", "mock"]) == 2


def test_failed_inventory_keeps_static_and_ai_results(args, tmp_path, monkeypatch, capsys):
    collect = Mock(side_effect=OSError("private error"))
    monkeypatch.setattr(cli, "collect", collect)
    ai = ["--ai", "assist", "--provider", "mock"]
    assert cli.main([*args, *AWS, "--profile", "inventory", *ai]) == 1
    assert collect.call_args.args[:3] == ("111111111111", REGION, "inventory")
    raw = (tmp_path / "architecture.json").read_text(encoding="utf-8")
    assert "private error" not in raw + capsys.readouterr().err
    data = json.loads(raw)
    assert data["nodes"] and data["ai_usage"]["provider"] == "mock"
    assert "inventory" not in data and "comparison" not in data
    assert data["diagnostics"][-1]["code"] == "AWS_TARGET_FAILED"


def test_failed_inference_does_not_block_inventory(args, tmp_path, monkeypatch):
    api = Mock(side_effect=TimeoutError("private error"))
    monkeypatch.setattr(providers, "api_request", api)
    inventory = {"account": "111111111111", "region": REGION, "items": [], "coverage": {}}
    collect = Mock(return_value=inventory)
    monkeypatch.setattr(cli, "collect", collect)
    ai = ["--ai", "assist", "--provider", "openai", "--openai-model", "demo", *PRICES]
    assert cli.main([*args, *AWS, "--profile", "inventory", *ai]) == 0
    api.assert_called_once()
    collect.assert_called_once()
    raw = (tmp_path / "architecture.json").read_text(encoding="utf-8")
    assert "private error" not in raw
    data = json.loads(raw)
    assert data["inventory"] == inventory
    assert any(d["code"] == "OPENAI_SKIPPED" for d in data["diagnostics"])


def test_openai_budget_refusal_never_dispatches_inference(args, monkeypatch, capsys):
    api = Mock(return_value={"input_tokens": 12})
    monkeypatch.setattr(providers, "api_request", api)
    ai = ["--ai", "assist", "--provider", "openai", "--openai-model", "demo", *PRICES]
    assert cli.main([*args, *ai, "--budget-usd", "0.000001", "--fail-on-warning"]) == 3
    assert [call.args[0] for call in api.call_args_list] == ["responses/input_tokens"]
    assert "予算上限" in capsys.readouterr().err
