"""Default Web startup, saved options, and isolation from legacy defaults."""

import re
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import cloud, web


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    for key in ("AWS_PROFILE", "AWS_REGION", "BEDROCK_MODEL_ID", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "ignored")
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", "https://ignored.invalid")
    for name in ("boto3.Session", "http.client.HTTPSConnection", "subprocess.Popen"):
        monkeypatch.setattr(name, Mock(side_effect=AssertionError("unexpected connection")))
    root = tmp_path / "orders"
    root.mkdir()
    (root / "a.yaml").write_text("Resources:\n  Test:\n    Type: AWS::S3::Bucket\n")
    app = web.create_app(root, None, tmp_path / "db", 8765, root)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        c.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', c.get("/").text)[1]
        yield c


def normal(ui):
    h = ui.get("/api/runs").json()
    return {"use_saved": True, "settings_revision": h["settings_revision"]}


def test_no_ambient_selection_or_activation(ui, monkeypatch):
    opts = ui.get("/api/defaults").json()
    assert opts["environment"] == "unified"
    assert opts["providers"] == ["bedrock", "codex", "openai", "mock"]
    assert opts["region"] == opts["model"] == opts["endpoint"] == ""
    assert ui.post("/api/provider-check", json={"ai": True}).status_code == 422
    assert ui.put("/api/preferences", json={"ai_enabled": True}).status_code == 422
    assert ui.post("/api/runs", json={"use_saved": True}).status_code == 409
    assert ui.post("/api/runs", json={**normal(ui), "ai": True}).status_code == 422
    assert ui.post("/api/runs", json=normal(ui)).is_success
    settings = {"provider": "mock", "ai_enabled": False, "mcp_enabled": True}
    ui.put("/api/preferences", json=settings).raise_for_status()
    enrich = Mock(wraps=cloud.enrich)
    monkeypatch.setattr(cloud, "enrich", enrich)
    disabled = normal(ui)
    assert ui.post("/api/runs", json=disabled).is_success
    enrich.assert_not_called()
    settings["ai_enabled"] = True
    ui.put("/api/preferences", json=settings).raise_for_status()
    assert ui.get("/api/runs").json()["active_provider"] == "mock"
    assert ui.post("/api/runs", json=disabled).status_code == 409
    enrich.assert_not_called()
    assert ui.post("/api/runs", json=normal(ui)).is_success
    assert enrich.call_args.args[1].provider == "mock"
    assert ui.get("/api/defaults").json()["saved"]["mcp_enabled"] is True


def test_saved_ai_rechecked_after_analysis(ui, monkeypatch):
    ui.put("/api/preferences", json={"provider": "mock", "ai_enabled": True}).raise_for_status()
    original = web.analyze_project

    def changing(*args, **kwargs):
        graph = original(*args, **kwargs)
        ui.put("/api/preferences", json={"ai_enabled": False}).raise_for_status()
        return graph

    monkeypatch.setattr(web, "analyze_project", changing)
    monkeypatch.setattr(cloud, "enrich", Mock(side_effect=AssertionError("revoked")))
    assert ui.post("/api/runs", json=normal(ui)).status_code == 409
    assert not ui.get("/api/runs").json()["runs"]


def test_bedrock_requires_destination_and_profile(ui):
    body = {
        "ai": True,
        "provider": "bedrock",
        "bedrock_model": "example",
        "bedrock_region": "us-east-1",
        "input_rate": "1",
        "output_rate": "2",
        "budget_usd": "1",
    }
    for patch in ({"bedrock_endpoint": ""}, {"bedrock_profile": "a"}):
        assert ui.post("/api/preview", json={**body, **patch}).status_code == 422
    url = "https://bedrock-runtime.us-east-1.amazonaws.com"
    allowed = {**body, "bedrock_profile": "local", "bedrock_endpoint": ""}
    assert ui.post("/api/preview", json=allowed).json()["endpoint"] == url
    assert ui.put("/api/preferences", json={**allowed, "ai_enabled": True}).is_success
    assert ui.get("/api/defaults").json()["saved"]["bedrock_endpoint"] == ""


def test_failed_inventory_keeps_independent_results(ui, monkeypatch):
    body = {"mode": "verify", "account": "1" * 12, "region": "us-east-1"}
    assert ui.post("/api/runs", json=body).status_code == 422
    assert (
        ui.post("/api/cfn/stacks", json={"account": "1" * 12, "region": "us-east-1"}).status_code
        == 422
    )
    collect = Mock(side_effect=TimeoutError("must not expose exception details"))
    monkeypatch.setattr(cloud, "collect", collect)
    rid = ui.post("/api/runs", json={**body, "profile": "selected"}).json()["id"]
    graph = ui.get(f"/api/runs/{rid}").json()
    assert graph["metadata"]["partial"] and len(graph["nodes"]) == 1
    assert "comparison" not in graph and "inventory" not in graph
    assert graph["targets"][0]["error"] == "TimeoutError"
    assert "must not expose" not in str(graph)
    assert graph["diagnostics"][-1]["code"] == "AWS_TARGET_FAILED"
    assert collect.call_count == 1


@pytest.mark.parametrize(
    "key", ["ai", "investigation", "review_relations", "auto_model", "bedrock_count_tokens"]
)
def test_connection_flags_require_a_boolean(ui, key):
    body = {"provider": "mock", "ai": True, key: "yes"}
    assert ui.post("/api/preview", json=body).status_code == 422
    assert ui.post("/api/runs", json=body).status_code == 422
    assert not ui.get("/api/runs").json()["runs"]


def test_sync_run_cancelled_while_preparing_inventory(ui, monkeypatch):
    api = Mock()
    api.get_caller_identity.return_value = {"Account": "1" * 12}

    def cancel(*args, **kwargs):
        assert ui.post("/api/cancel").raise_for_status().json()["cancelled"]
        return api

    session = Mock()
    session.client.side_effect = cancel
    monkeypatch.setattr("boto3.Session", Mock(return_value=session))
    result = ui.post(
        "/api/runs",
        json={
            "mode": "inventory",
            "account": "1" * 12,
            "profile": "test",
            "region": "eu-west-1",
            "limit": 1,
        },
    )
    assert result.status_code == 409
    assert not api.mock_calls
    assert not ui.get("/api/runs").json()["runs"]


@pytest.mark.parametrize(
    "failure",
    [None, {}, {"Account": 123}, {"Account": "garbage"}, ValueError("SECRET_PROVIDER_MESSAGE")],
)
def test_bad_identity_reply_preserves_the_design_without_claiming_account_mismatch(
    ui, monkeypatch, failure
):
    session = Mock()
    session.return_value.client.return_value.get_caller_identity.side_effect = [failure]
    monkeypatch.setattr("boto3.Session", session)
    body = {"mode": "inventory", "region": "us-east-1", "account": "1" * 12, "profile": "example"}
    result = ui.post("/api/runs", json=body).raise_for_status().json()
    data = ui.get(f"/api/runs/{result['id']}").json()
    assert data["nodes"] and data["metadata"]["partial"]
    assert "SECRET_PROVIDER_MESSAGE" not in str(data)
    assert data["diagnostics"][-1]["code"] == "AWS_TARGET_FAILED"
    assert "アカウント不一致" not in data["diagnostics"][-1]["scope"]
    assert session.return_value.client.call_count == 1


def test_saved_auto_model_ignores_temporary_instruction(ui):
    body = {
        "provider": "bedrock",
        "ai_enabled": True,
        "auto_model": True,
        "bedrock_profile": "team",
        "bedrock_region": "us-east-1",
        "bedrock_endpoint": "",
        "instruction": "summary",
        "input_rate": "1",
        "output_rate": "2",
        "budget_usd": "1",
    }
    result = ui.put("/api/preferences", json={**body, "haiku": "model-haiku"})
    assert result.status_code == 422
    ui.put("/api/preferences", json={**body, "sonnet": "model-sonnet"}).raise_for_status()
    assert "instruction" not in ui.get("/api/defaults").json()["saved"]
