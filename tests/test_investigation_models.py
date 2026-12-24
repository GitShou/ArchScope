import json
import re
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from archscope.cloud import Options, preview
from archscope.investigation_models import InvestigationModels
from archscope.limits import Ledger
from archscope.web import create_app

BEDROCK = {
    "ai": True,
    "investigation": True,
    "provider": "bedrock",
    "bedrock_region": "us-east-1",
    "bedrock_count_tokens": True,
    "bedrock_model": "first",
    "budget_usd": "1",
    "input_rate": "2",
    "output_rate": "3",
    "switch_round": 2,
    "switch_model": "last",
    "switch_input_rate": "6",
    "switch_output_rate": "10",
}

MESSAGES = [{"role": "user", "content": [{"text": "offline"}]}]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", raising=False)
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("AWS")))
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(side_effect=AssertionError("API")))
    monkeypatch.setattr("subprocess.Popen", Mock(side_effect=AssertionError("CLI")))


def invoke(models, step, usage):
    return models.converse(step, usage, messages=MESSAGES, inferenceConfig={"maxTokens": 100})


def preview_for(**settings):
    opts = Options(**{**BEDROCK, **settings})
    return preview({"nodes": {}, "metadata": {}, "diagnostics": []}, opts, opts.check())


def test_schedule_is_explicit_and_bound_to_preview():
    result = preview_for()
    assert result["model_schedule"] == [
        {"start_round": 1, "model": "first", "input_rate": "2", "output_rate": "3"},
        {"start_round": 2, "model": "last", "input_rate": "6", "output_rate": "10"},
    ]
    for update in (
        {"switch_round": 3},
        {"switch_model": "other"},
        {"switch_input_rate": "2"},
        {"switch_output_rate": "5"},
    ):
        assert preview_for(**update)["preview_digest"] != result["preview_digest"]
    disabled = preview_for(switch_round=0)
    assert len(disabled["model_schedule"]) == 1
    assert disabled == preview_for(switch_round=0, switch_model="ignored", switch_output_rate="")
    assert "model_schedule" not in preview_for(switch_round=0, investigation=False)


@pytest.mark.parametrize(
    "settings",
    [
        {"ai": False, "investigation": False},
        {"investigation": False},
        {"switch_round": 1},
        {"switch_round": 6},
        {"switch_model": ""},
        {"switch_model": "first"},
        {"switch_model": "bad id"},
        {"switch_input_rate": ""},
        {"switch_input_rate": "Infinity"},
        {"switch_output_rate": "0"},
        {"switch_output_rate": "NaN"},
    ],
)
def test_invalid_switch_never_uses_first_model_settings(settings):
    with pytest.raises(HTTPException) as error:
        preview_for(**settings)
    assert error.value.status_code == 422


def test_bedrock_combines_both_models_and_reuses_private_endpoint(monkeypatch, tmp_path):
    endpoint = "https://vpce-private.bedrock-runtime.us-east-1.vpce.amazonaws.com"
    opts = Options(**BEDROCK, bedrock_endpoint=endpoint, auto_model=True, opus="auto")
    runtime = opts.check()
    ledger = Ledger(tmp_path / "limits.db", "test")
    runtime.monthly = (ledger, Decimal("0.1"))
    api = Mock()
    session = Mock()
    session.return_value.client.return_value = api
    monkeypatch.setattr("boto3.Session", session)
    api.count_tokens.return_value = {"inputTokens": 10}
    api.converse.return_value = {"usage": {"inputTokens": 10, "outputTokens": 20}}
    models = InvestigationModels(runtime)
    usage = {}
    for step in (1, 2, 3):
        invoke(models, step, usage)
    assert [models.model_for(i) for i in (1, 2, 3)] == ["auto", "last", "last"]
    for calls in (api.count_tokens, api.converse):
        assert [c.kwargs["modelId"] for c in calls.call_args_list] == ["auto", "last", "last"]
    assert all(
        c.kwargs["endpoint_url"] == endpoint for c in session.return_value.client.call_args_list
    )
    assert usage["input_tokens"] == 30 and usage["output_tokens"] == 60
    assert usage["api_attempts"] == 6
    assert Decimal(usage["estimated_usd"]) == Decimal(ledger.update(0)[1]) == Decimal("0.00060")
    assert [
        (row["model"], row["requests"], row["api_attempts"], Decimal(row["estimated_usd"]))
        for row in usage["models"]
    ] == [("auto", 1, 2, Decimal("0.00008")), ("last", 2, 4, Decimal("0.00052"))]


@pytest.mark.parametrize("boundary", ["run", "month", "cancel"])
def test_switch_cannot_reset_budget_or_ignore_cancellation(monkeypatch, tmp_path, boundary):
    # First request costs 0.00008, second reserves up to 0.00106. Either
    # request fits alone, but the two together must stop at the given limit.
    runtime = Options(**{**BEDROCK, "budget_usd": "0.0011" if boundary == "run" else "1"}).check()
    ledger = Ledger(tmp_path / "limits.db", "test")
    runtime.monthly = (ledger, Decimal("0.0011") if boundary == "month" else None)
    session = Mock()
    api = session.return_value.client.return_value
    monkeypatch.setattr("boto3.Session", session)
    api.count_tokens.return_value = {"inputTokens": 10}
    api.converse.return_value = {"usage": {"inputTokens": 10, "outputTokens": 20}}

    def check():
        if boundary == "cancel" and api.count_tokens.call_count == 2:
            raise InterruptedError

    runtime.check_cancel = check
    models = InvestigationModels(runtime)
    usage = {}
    invoke(models, 1, usage)
    with pytest.raises(
        InterruptedError if boundary == "cancel" else ValueError,
        match=None if boundary == "cancel" else "budget",
    ):
        invoke(models, 2, usage)
    assert api.converse.call_count == 1 and api.count_tokens.call_count == 2
    assert usage["api_attempts"] == 3 and usage["models"][1]["api_attempts"] == 1
    assert Decimal(usage["estimated_usd"]) == Decimal(ledger.update(0)[1]) == Decimal("0.00008")
    assert "usage_unknown" not in usage and "reserved_usd" not in usage


@pytest.mark.parametrize("failed_round", [1, 2])
def test_openai_timeout_cannot_be_retried_or_charged_to_other_model(
    monkeypatch, tmp_path, failed_round
):
    runtime = Options(**{**BEDROCK, "provider": "openai", "openai_model": "first"}).check(
        "personal"
    )
    ledger = Ledger(tmp_path / "limits.db", "test")
    runtime.monthly = (ledger, None)
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    count = {"input_tokens": 10}
    first = {
        "status": "completed",
        "usage": {"input_tokens": 10, "output_tokens": 20},
        "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}],
    }
    api = Mock(side_effect=[count, first] * (failed_round - 1) + [count, TimeoutError()])
    monkeypatch.setattr("archscope.providers.api_request", api)
    models = InvestigationModels(runtime)
    usage = {}
    if failed_round == 2:
        invoke(models, 1, usage)
    with pytest.raises(TimeoutError):
        invoke(models, failed_round, usage)
    with pytest.raises(ValueError, match="usage"):
        invoke(models, failed_round + 1, usage)
    assert [c.args[1]["model"] for c in api.call_args_list] == ["first", "first", "last", "last"][
        : 2 * failed_round
    ]
    assert usage["api_attempts"] == 2 * failed_round
    assert usage["usage_unknown"] and usage["models"][-1]["usage_unknown"]
    reserved = Decimal(usage["reserved_usd"])
    assert reserved == Decimal(usage["models"][-1]["reserved_usd"])
    assert reserved == Decimal("0.00106" if failed_round == 2 else "0.00032")
    actual = Decimal(usage.get("estimated_usd", "0"))
    assert actual == Decimal("0.00008" if failed_round == 2 else "0")
    assert actual + reserved == Decimal(ledger.update(0)[1])
    assert "estimated_usd" not in usage["models"][-1]


@pytest.mark.parametrize("provider,first", [("codex", "default"), ("mock", "offline")])
def test_unmetered_switch_preserves_provider_and_counts_logical_requests(
    monkeypatch, provider, first
):
    runtime = Options(
        ai=True, provider=provider, investigation=True, switch_round=2, switch_model="last"
    ).check("personal")
    models = InvestigationModels(runtime)

    def infer(client, prompt, schema):
        client.calls += 1
        return "{}", {"input_tokens": 11, "output_tokens": 9}

    monkeypatch.setattr("archscope.codex_cli.infer", infer)
    usage = {}
    invoke(models, 1, usage)
    with pytest.raises(ValueError, match="round"):
        invoke(models, 1, usage)
    invoke(models, 2, usage)
    assert [r["model"] for r in usage["models"]] == [first, "last"]
    assert [r["requests"] for r in usage["models"]] == [1, 1]
    assert usage["api_attempts"] == (2 if provider == "codex" else 0)
    assert usage["input_tokens"] == (22 if provider == "codex" else 0)
    assert "estimated_usd" not in usage and "reserved_usd" not in usage
    assert all(c.provider == provider for c in models.clients.values())


def test_web_switch_binds_prices_before_dispatch_and_records_both_models(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (tmp_path / "main.yaml").write_text("""Resources:
  Data: {Type: AWS::DynamoDB::Table}
  Worker:
    Type: AWS::Lambda::Function
    Properties:
      Handler: job.run
      Environment:
        Variables:
          TABLE: !Ref Data
""")
    (tmp_path / "job.py").write_text("def run():\n    custom.put_item(Item='DO_NOT_SEND')")
    session = Mock()
    api = session.return_value.client.return_value
    api.count_tokens.return_value = {"inputTokens": 10}

    def reply(**request):
        assert "DO_NOT_SEND" not in str(request)
        step = {"action": "e0" if request["modelId"] == "first" else "stop", "proposals": []}
        return {
            "usage": {"inputTokens": 10, "outputTokens": 20},
            "output": {"message": {"content": [{"text": json.dumps(step)}]}},
        }

    api.converse.side_effect = reply
    monkeypatch.setattr("boto3.Session", session)
    app = create_app(tmp_path, None, tmp_path / "db.sqlite", 8765, tmp_path, deployment="company")
    with TestClient(app, base_url="http://127.0.0.1:8765") as ui:
        token = re.search('name="session" content="(.*?)"', ui.get("/").text)[1]
        ui.headers.update({"X-Archscope": token})
        plan = ui.post("/api/preview", json=BEDROCK).json()
        opts = {**BEDROCK, "preview_digest": plan["preview_digest"]}
        assert ui.post("/api/runs", json={**opts, "switch_output_rate": "15"}).status_code == 422
        session.assert_not_called()
        assert ui.post("/api/runs", json=opts).is_success
        graph = ui.get("/api/runs/1").json()
        assert graph["investigation"]["reason"] == "complete"
        assert graph["investigation"]["history"][0]["model"] == "first"
        usage = graph["ai_usage"]
        assert [m["model"] for m in usage["models"]] == ["first", "last"]
        assert usage["api_attempts"] == 4
        assert (
            Decimal(usage["estimated_usd"])
            == Decimal(ui.get("/api/defaults").json()["month_total"])
            == Decimal("0.00034")
        )
