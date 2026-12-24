"""Exercise shared connection rules through the public Web and CLI entry points."""

import argparse
import json
import re
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope.bedrock import options
from archscope.cli import main
from archscope.web import create_app


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    for name in ("boto3.Session", "http.client.HTTPSConnection", "subprocess.Popen"):
        monkeypatch.setattr(name, Mock(side_effect=AssertionError("unexpected connection")))
    root = tmp_path / "source"
    root.mkdir()
    (root / "orders.yaml").write_text(
        "Resources:\n  Orders:\n    Type: AWS::S3::Bucket\n"
        "  Report:\n    Type: AWS::Lambda::Function\n    DependsOn: Orders\n"
    )
    return root


def web(root, env):
    app = create_app(root, None, root.parent / "history.sqlite", 8765, root, deployment=env)
    ui = TestClient(app, base_url="http://127.0.0.1:8765")
    ui.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', ui.get("/").text)[1]
    return ui


@pytest.mark.parametrize(
    "env,allowed,blocked",
    [
        ("company", ["bedrock", "mock"], "codex"),
        ("personal", ["codex", "openai", "mock"], "bedrock"),
    ],
)
def test_same_selection_and_refusal(project, env, allowed, blocked, monkeypatch, capsys):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    url = "https://bedrock-runtime.us-east-1.amazonaws.com"
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", url)
    monkeypatch.setenv("BEDROCK_MODEL_ID", "example")
    ui = web(project, env)
    args = ["generate", "--repo", str(project), "--environment", env, "--preview"]
    defaults = ui.get("/api/defaults").json()
    assert defaults["providers"] == allowed
    assert defaults["region"] == "us-east-1"
    assert defaults["model"] == ("example" if env == "company" else "")
    assert defaults["endpoint"] == (url if env == "company" else "")
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["provider"] == allowed[0]
    assert main([*args, "--provider", blocked]) == 2
    denied = {"provider": blocked, "ai": True}
    assert ui.put("/api/preferences", json=denied).status_code == 422
    assert ui.post("/api/preview", json=denied).status_code == 422
    assert ui.get("/api/defaults").json()["saved"] == {}
    assert main([*args, "--provider", "mock"]) == 0
    result = ui.post("/api/preview", json={"ai": True, "provider": "mock"}).json()
    assert result["provider"] == json.loads(capsys.readouterr().out)["provider"] == "mock"


@pytest.mark.parametrize("env", ["company", "personal"])
def test_local_analysis_consistent_across_entry_points(project, env):
    ui = web(project, env)
    run = ui.post("/api/runs", json={"mode": "offline", "ai": False}).json()
    graph = ui.get(f"/api/runs/{run['id']}").json()
    out = project.parent / "output"
    assert (
        main(["generate", "--repo", str(project), "--output", str(out), "--environment", env]) == 0
    )
    generated = json.loads((out / "architecture.json").read_text("utf8"))
    assert len(generated["nodes"]) == 2 and generated["edges"]
    for field in ("nodes", "edges", "diagnostics"):
        assert graph[field] == generated[field]


@pytest.mark.parametrize(
    "account,region,limit",
    [("1" * 11, "us-east-1", 1), ("1" * 12, "us-1", 1), ("1" * 12, "us-east-1", 1001)],
)
def test_invalid_inventory_request_is_local(project, account, region, limit):
    args = [
        "generate",
        "--repo",
        str(project),
        "--aws-account",
        account,
        "--region",
        region,
        "--max-api-calls",
        str(limit),
    ]
    assert main(args) == 2
    request = {"mode": "inventory", "account": account, "region": region, "limit": limit}
    ui = web(project, "company")
    assert ui.post("/api/runs", json=request).status_code == 422
    assert ui.get("/api/runs").json()["runs"] == []


def test_bedrock_defaults_do_not_supply_a_cli_region(project, monkeypatch):
    def parse(env="company"):
        parser = argparse.ArgumentParser()
        options(parser, env=env)
        return parser.parse_args([])

    for name in (
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
        "AWS_ENDPOINT_URL_BEDROCK_RUNTIME",
        "BEDROCK_MODEL_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    ui = web(project, "company")
    defaults = ui.get("/api/defaults").json()
    assert (defaults["region"], defaults["endpoint"], defaults["model"]) == (
        "ap-northeast-1",
        "",
        "",
    )
    args = parse()
    assert args.bedrock_region is args.bedrock_endpoint is args.bedrock_model is None

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    assert parse().bedrock_region == "us-west-2"
    url = "https://bedrock-runtime.eu-west-1.amazonaws.com"
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", url)
    monkeypatch.setenv("BEDROCK_MODEL_ID", "example")
    args = parse()
    assert (args.bedrock_region, args.bedrock_endpoint, args.bedrock_model) == (
        "eu-west-1",
        url,
        "example",
    )
    assert ui.get("/api/defaults").json()["region"] == "eu-west-1"
    unified = parse("unified")
    assert unified.bedrock_region is unified.bedrock_endpoint is unified.bedrock_model is None
