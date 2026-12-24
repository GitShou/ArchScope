"""Synthetic cancellation, accounting, and diagnostics at the service boundary."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from archscope import aws, providers
from archscope.cloud import Options, execute
from archscope.investigate import Progress, observe
from archscope.limits import Ledger, Usage, inventory, metered, prices


def test_cancel_during_monthly_reservation_never_dispatches(tmp_path, monkeypatch):
    ledger = Ledger(tmp_path / "usage.db", "test")
    progress = Progress()
    runtime = SimpleNamespace(
        monthly=(ledger, Decimal(1)),
        calls=0,
        check_cancel=progress.check,
        usage=Usage(),
    )
    update = ledger.update

    def cancel(amount, limit=None, month=None):
        if amount > 0:
            progress.cancel.set()
        return update(amount, limit, month or "2000-01")

    monkeypatch.setattr(ledger, "update", cancel)
    with pytest.raises(InterruptedError):
        metered(runtime, Decimal("0.8"), lambda: pytest.fail("inference after cancellation"))
    assert runtime.calls == 0 and not runtime.usage.unknown
    assert runtime.usage.reserved_usd is None
    assert Decimal(update(0, month="2000-01")[1]) == 0


@pytest.mark.parametrize("field", ["input_rate", "output_rate", "budget_usd"])
def test_unsupported_decimal_precision_never_becomes_free(field):
    values = {"input_rate": "1", "output_rate": "1", "budget_usd": "1"}
    with pytest.raises(ValueError):
        prices(SimpleNamespace(**{**values, field: "1e-99999999"}))


def test_charge_below_rounding_threshold_cannot_bypass_exhausted_cap(tmp_path):
    ledger = Ledger(tmp_path / "usage.db", "test")
    ledger.update(Decimal(1))
    with pytest.raises(ValueError, match="budget"):
        ledger.update(Decimal("1e-50"), Decimal(1))


@pytest.mark.parametrize("operation", ["inventory", "investigation", "bedrock"])
def test_cancel_during_client_preparation_prevents_service_call(operation, monkeypatch):
    progress = Progress()
    api = Mock()
    api.get_caller_identity.return_value = {"Account": "111111111111"}
    api.count_tokens.return_value = {"inputTokens": 10}

    def connect(*a, **kw):
        progress.cancel.set()
        return api

    monkeypatch.setattr("boto3.Session", Mock(return_value=SimpleNamespace(client=connect)))
    with pytest.raises(InterruptedError):
        if operation == "inventory":
            aws.collect("111111111111", "eu-west-1", "example", progress=progress)
        elif operation == "investigation":
            opts = Options(account="111111111111", region="eu-west-1", profile="example")
            observe(opts, "AWS::EC2::Instance", "synthetic", progress)
        else:
            runtime = Options(
                ai=True,
                provider="bedrock",
                bedrock_profile="example",
                bedrock_region="eu-west-1",
                bedrock_endpoint="",
                bedrock_model="demo",
                input_rate="1",
                output_rate="1",
                budget_usd="1",
                bedrock_count_tokens=True,
            ).check("unified")
            runtime.check_cancel = progress.check
            runtime.converse(modelId="demo", messages=[], inferenceConfig={"maxTokens": 10})
    assert not api.mock_calls


def test_cancel_before_token_count_skips_openai(monkeypatch):
    progress = Progress()
    runtime = Options(
        ai=True,
        provider="openai",
        openai_model="demo",
        input_rate="1",
        output_rate="1",
        budget_usd="1",
    ).check("unified")
    runtime.check_cancel = progress.check
    progress.cancel.set()
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    api = Mock(return_value={"input_tokens": 10})
    monkeypatch.setattr(providers, "api_request", api)
    with pytest.raises(InterruptedError):
        providers.openai_call(runtime, "test", {}, 10)
    api.assert_not_called()
    assert runtime.calls == 0


def test_cancelled_reply_settles_actual_cost_but_cannot_seed_the_next_run(tmp_path, monkeypatch):
    progress = Progress()
    opts = Options(
        ai=True,
        provider="openai",
        openai_model="demo",
        input_rate="1",
        output_rate="1",
        budget_usd="1",
    )
    runtime = opts.check("unified")
    ledger = Ledger(tmp_path / "ledger.sqlite", "test")
    runtime.monthly = (ledger, None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")

    def send(path, *args, **kwargs):
        if path == "responses/input_tokens":
            return {"input_tokens": 10}
        progress.cancel.set()
        return {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": '{"proposals":[]}'}],
                }
            ],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }

    def data():
        return {"diagnostics": [], "candidates": [{"from": "a", "to": "b", "operation": "PutItem"}]}

    api = Mock(side_effect=send)
    monkeypatch.setattr(providers, "api_request", api)
    with pytest.raises(InterruptedError):
        execute(data(), opts, runtime, progress=progress)
    assert Decimal(ledger.update(0)[1]) == Decimal("0.000015")
    assert runtime.usage.measured and not runtime.usage.unknown
    assert runtime.usage.reserved_usd is None
    next_run = data()
    execute(next_run, opts, opts.check("unified"))
    assert not next_run["ai_usage"]["cache_hit"]
    assert api.call_count == 4


def test_cancelled_inventory_reply_cannot_enter_project_cache():
    progress = Progress()
    progress.inventory = {}
    opts = Options(
        mode="inventory", account="1" * 12, region="eu-west-1", profile="demo", cache_minutes=5
    )

    def fetch(*args):
        progress.cancel.set()
        return {"coverage": {"example": "complete"}, "items": [], "calls": 1}

    with pytest.raises(InterruptedError):
        inventory(fetch, opts, opts, 1, progress)
    assert not progress.inventory
