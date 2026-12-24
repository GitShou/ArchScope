"""Unified-mode Bedrock contracts. Replace the SDK and HTTPS transport before app startup."""

import re
from decimal import Decimal
from unittest.mock import Mock

import pytest
from botocore.exceptions import EndpointConnectionError
from fastapi.testclient import TestClient

from archscope import web

STANDARD = "https://bedrock-runtime.us-east-1.amazonaws.com"
PRIVATE = "https://vpce-123-demo.bedrock-runtime.us-east-1.vpce.amazonaws.com"
# Reserve for 100 input and up to 1,024 output tokens, settle for 100 and 20.
RESERVE = "0.003272"
ACTUAL = Decimal("0.000260")
OPTIONS = {
    "ai": True,
    "provider": "bedrock",
    "bedrock_region": "us-east-1",
    "bedrock_profile": "selected",
    "bedrock_endpoint": "",
    "bedrock_count_tokens": True,
    "bedrock_model": "manual",
    "auto_model": True,
    "haiku": "lite",
    "sonnet": "normal",
    "opus": "deep",
    "input_rate": "2",
    "output_rate": "3",
    "budget_usd": RESERVE,
    "monthly_usd": RESERVE,
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    for key in ("AWS_PROFILE", "AWS_REGION", "BEDROCK_MODEL_ID"):
        monkeypatch.setenv(key, "ignored")
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", "https://ignored.invalid")
    sdk, config, http = Mock(), Mock(), Mock()
    api = sdk.return_value.client.return_value
    api.count_tokens.return_value = {"inputTokens": 100}
    api.converse.return_value = {
        "output": {"message": {"content": [{"text": '{"proposals":[]}'}]}},
        "usage": {"inputTokens": 100, "outputTokens": 20},
    }
    config.return_value.get_config_variable.return_value = None
    http.return_value.send.return_value.status_code = 403
    monkeypatch.setattr("boto3.Session", sdk)
    monkeypatch.setattr("archscope.bedrock_check.Session", config)
    monkeypatch.setattr("archscope.bedrock_check.URLLib3Session", http)
    monkeypatch.setattr("archscope.bedrock_check.get_environ_proxies", Mock(return_value={}))
    root = tmp_path / "orders"
    root.mkdir()
    (root / "template.yaml").write_text("""Resources:
  Orders:
    Type: AWS::DynamoDB::Table
  Create:
    Type: AWS::Lambda::Function
    Properties:
      Handler: create_order.handler
      Environment:
        Variables:
          TABLE_NAME: !Ref Orders
""")
    (root / "create_order.py").write_text(
        "def handler(event,ctx):\n    custom.put_item(Item='REDACT_ME')\n"
    )
    server = web.create_app(root, None, tmp_path / "db", 8765, root)
    with TestClient(server, base_url="http://127.0.0.1:8765") as ui:
        ui.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', ui.get("/").text)[1]
        yield ui, sdk, api, http


def run(ui, body):
    preview = ui.post("/api/preview", json=body).raise_for_status().json()
    assert len(preview["requests"]) == 1 and "REDACT_ME" not in str(preview)
    request = {**body, "preview_digest": preview["preview_digest"]}
    rid = ui.post("/api/runs", json=request).raise_for_status().json()["id"]
    return ui.get(f"/api/runs/{rid}").raise_for_status().json()


def spent(ui):
    return Decimal(ui.get("/api/defaults").json()["month_total"])


@pytest.mark.parametrize("endpoint,expected", [("", STANDARD), (PRIVATE + "/", PRIVATE)])
def test_selected_transport_and_probe_never_infer(app, endpoint, expected):
    ui, sdk, api, http = app
    body = {**OPTIONS, "bedrock_endpoint": endpoint}
    preview = ui.post("/api/preview", json=body).json()
    assert preview["endpoint"] == expected and preview["model"] == "normal"
    sdk.assert_not_called()
    http.assert_not_called()
    assert "403" in ui.post("/api/bedrock-https", json=body).json()["message"]
    request = http.return_value.send.call_args.args[0]
    assert request.method == "HEAD" and request.url == expected + "/"
    assert "Authorization" not in request.headers
    sdk.assert_not_called()
    assert "CountTokens" in ui.post("/api/provider-check", json=body).json()["message"]
    sdk.assert_called_once_with(profile_name="selected", region_name="us-east-1")
    assert api.count_tokens.call_args.kwargs["modelId"] == "normal"
    api.converse.assert_not_called()
    assert not spent(ui)

    graph = run(ui, body)
    usage = graph["ai_usage"]
    assert usage["mode"] == ("standard" if expected == STANDARD else "private")
    assert usage["api_attempts"] == 2
    assert Decimal(usage["estimated_usd"]) == spent(ui) == ACTUAL
    assert usage["input_tokens"] == 100 and usage["output_tokens"] == 20
    assert "REDACT_ME" not in str(api.mock_calls) and PRIVATE not in str(graph)
    assert sdk.call_count == 2 and sdk.call_args_list[0] == sdk.call_args_list[1]
    assert http.return_value.send.call_count == 1
    client = sdk.return_value.client
    assert client.call_count == 2
    for args, kwargs in client.call_args_list:
        assert args == ("bedrock-runtime",) and kwargs["endpoint_url"] == expected
        assert kwargs["config"].ignore_configured_endpoint_urls
        assert kwargs["config"].retries["total_max_attempts"] == 1
    assert api.converse.call_args.kwargs["modelId"] == "normal"
    assert (
        api.count_tokens.call_args.kwargs["input"]["converse"]["messages"]
        == (api.converse.call_args.kwargs["messages"])
    )
    assert run(ui, body)["ai_usage"]["cache_hit"]
    assert sdk.call_count == 2 and spent(ui) == ACTUAL


@pytest.mark.parametrize(
    "change,model",
    [
        ({"auto_model": False, "instruction": "要約"}, "manual"),
        ({"instruction": "要約"}, "lite"),
        ({"instruction": "保存"}, "normal"),
        ({"investigation": True, "instruction": "要約"}, "deep"),
    ],
)
def test_explicit_and_selected_models(app, change, model):
    ui, sdk, api, _ = app
    body = {**OPTIONS, **change}
    assert ui.post("/api/preview", json=body).json()["model"] == model
    sdk.assert_not_called()
    ui.post("/api/provider-check", json=body).raise_for_status()
    assert api.count_tokens.call_args.kwargs["modelId"] == model
    api.converse.assert_not_called()


@pytest.mark.parametrize(
    "patch",
    [
        {"sonnet": ""},
        {"bedrock_endpoint": PRIVATE + "/path"},
        {"bedrock_endpoint": PRIVATE, "bedrock_region": "eu-west-1"},
        {"bedrock_profile": ""},
        {"input_rate": "NaN"},
        {"output_rate": "0"},
    ],
)
def test_no_implicit_fallback(app, patch):
    ui, sdk, _, http = app
    for path in ("preview", "provider-check", "runs"):
        assert ui.post(f"/api/{path}", json={**OPTIONS, **patch}).status_code == 422
    sdk.assert_not_called()
    http.assert_not_called()


@pytest.mark.parametrize(
    "change", [{"bedrock_endpoint": PRIVATE}, {"sonnet": "other"}, {"input_rate": "1"}]
)
def test_preview_binds_route_model_and_prices(app, change):
    ui, sdk, _, _ = app
    digest = ui.post("/api/preview", json=OPTIONS).json()["preview_digest"]
    body = {**OPTIONS, "preview_digest": digest, **change}
    assert ui.post("/api/runs", json=body).status_code == 422
    sdk.assert_not_called()


@pytest.mark.parametrize("patch", [{"budget_usd": "0.003271"}, {"monthly_usd": "0"}])
def test_reservation_blocks_inference_and_preserves_static_results(app, patch):
    ui, _, api, _ = app
    graph = run(ui, {**OPTIONS, **patch})
    assert {"Create", "Orders"} <= {n["logical_id"] for n in graph["nodes"].values()}
    assert any(
        d["code"] == "BEDROCK_SKIPPED" and "予算" in d["scope"] for d in graph["diagnostics"]
    )
    api.converse.assert_not_called()
    assert not spent(ui)


def test_separate_caches_share_monthly_limit(app):
    ui, _, api, _ = app
    run(ui, OPTIONS)
    assert spent(ui) == ACTUAL
    blocked = run(ui, {**OPTIONS, "bedrock_endpoint": PRIVATE})
    assert any("予算" in d["scope"] for d in blocked["diagnostics"])
    assert api.count_tokens.call_count == 2 and api.converse.call_count == 1
    assert spent(ui) == ACTUAL


@pytest.mark.parametrize("failure", ["count_tokens", "converse"])
def test_vpce_error_never_retries_standard_and_keeps_unknown_usage_reserved(app, failure):
    ui, sdk, api, http = app
    getattr(api, failure).side_effect = EndpointConnectionError(endpoint_url=PRIVATE)
    graph = run(ui, {**OPTIONS, "bedrock_endpoint": PRIVATE})
    assert {"Create", "Orders"} <= {
        n["logical_id"] for n in graph["nodes"].values()
    } and PRIVATE not in str(graph)
    assert any("EndpointConnection" in d["scope"] for d in graph["diagnostics"])
    assert sdk.call_count == 1 and sdk.return_value.client.call_count == 1
    assert sdk.return_value.client.call_args.kwargs["endpoint_url"] == PRIVATE
    http.assert_not_called()
    if failure == "count_tokens":
        api.converse.assert_not_called()
        assert not spent(ui)
    else:
        assert graph["ai_usage"]["usage_unknown"]
        assert Decimal(graph["ai_usage"]["reserved_usd"]) == spent(ui) == Decimal(RESERVE)


@pytest.mark.parametrize("bad", [True, -1, "unknown"])
def test_probe_rejects_malformed_token_counts(app, bad):
    ui, _, api, _ = app
    api.count_tokens.return_value = {"inputTokens": bad}
    response = ui.post("/api/provider-check", json=OPTIONS)
    assert response.status_code == 502 and "CountTokens" in response.json()["detail"]
    api.converse.assert_not_called()
    assert not spent(ui)


@pytest.mark.parametrize("endpoint", ["", PRIVATE])
@pytest.mark.parametrize("operation", ["probe", "estimate", "converse"])
def test_profile_signature_wins_over_ambient_bearer(monkeypatch, tmp_path, endpoint, operation):
    """Use the real pinned SDK signer. Block all transport, including any fallback."""
    from archscope.cloud import Options

    config = tmp_path / "config"
    config.write_text("", encoding="ascii")
    credentials = tmp_path / "credentials"
    credentials.write_text(
        "[selected]\naws_access_key_id = EXPLICIT_FIXTURE\naws_secret_access_key = fixture\n",
        encoding="ascii",
    )
    monkeypatch.setenv("AWS_CONFIG_FILE", str(config))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(credentials))
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "ignored-bearer")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "ignored-ambient-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "ignored-ambient-secret")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", "https://ignored.invalid")
    send = Mock(side_effect=InterruptedError())
    monkeypatch.setattr("botocore.httpsession.URLLib3Session.send", send)
    runtime = Options(
        **{
            **OPTIONS,
            "bedrock_endpoint": endpoint,
            "bedrock_count_tokens": operation != "converse",
            "budget_usd": "1",
        }
    ).check("unified")
    with pytest.raises(InterruptedError):
        if operation == "probe":
            runtime.probe()
        else:
            runtime.converse(
                modelId="normal",
                messages=[{"role": "user", "content": [{"text": "fixture"}]}],
                inferenceConfig={"maxTokens": 1024},
            )
    send.assert_called_once()
    request = send.call_args.args[0]
    assert request.url == (endpoint or STANDARD) + "/model/normal/" + (
        "converse" if operation == "converse" else "count-tokens"
    )
    assert request.headers["Authorization"].startswith(
        b"AWS4-HMAC-SHA256 Credential=EXPLICIT_FIXTURE/"
    )
