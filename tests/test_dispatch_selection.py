"""A changed selection must stop the next dispatch, never erase a measured charge."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from archscope import cloud, codex_cli, projects, providers
from archscope.cloud import Options
from archscope.investigate import observe
from archscope.investigation_models import InvestigationModels
from archscope.limits import Ledger, Usage, metered
from archscope.run_lifecycle import RunPlan, SelectionChanged


def changed():
    raise SelectionChanged


@pytest.mark.parametrize("when", ["before", "after"])
def test_selection_change_respects_the_dispatch_boundary(tmp_path, monkeypatch, when):
    ledger = Ledger(tmp_path / "meter.sqlite", "scope")
    runtime = SimpleNamespace(
        monthly=(ledger, Decimal(1)),
        calls=0,
        usage=Usage(),
        input_rate=Decimal(1),
        output_rate=Decimal(1),
        check_cancel=lambda: None,
        check_selection=lambda: None,
    )
    update = ledger.update

    def reserve(amount, limit=None, month=None):
        receipt = update(amount, limit, month)
        if amount > 0 and when == "before":
            runtime.check_selection = changed
        return receipt

    def dispatch():
        runtime.check_selection = changed
        return {"usage": {"inputTokens": 10, "outputTokens": 5}}

    monkeypatch.setattr(ledger, "update", reserve)
    send = Mock(side_effect=dispatch)
    if when == "before":
        with pytest.raises(SelectionChanged):
            metered(runtime, Decimal("0.8"), send)
        send.assert_not_called()
        assert runtime.calls == 0 and not runtime.usage.measured
        assert Decimal(update(0)[1]) == 0
    else:
        metered(runtime, Decimal("0.8"), send)
        send.assert_called_once()
        assert runtime.calls == 1 and runtime.usage.measured
        assert Decimal(update(0)[1]) == Decimal("0.000015")
    assert not runtime.usage.unknown
    assert runtime.usage.reserved_usd is None


@pytest.mark.parametrize("provider", ["bedrock", "openai", "codex"])
def test_stale_saved_ai_is_stopped_after_preparation_before_any_prompt(provider, monkeypatch):
    settings = {
        "ai_enabled": True,
        "provider": provider,
        "bedrock_model": "sample",
        "bedrock_count_tokens": True,
        "bedrock_profile": "synthetic",
        "bedrock_region": "us-east-1",
        "bedrock_endpoint": "",
        "openai_model": "sample",
        "codex_model": "sample",
        "budget_usd": "1",
        "input_rate": "1",
        "output_rate": "1",
    }
    request = Options(
        use_saved=True, settings_revision=projects.settings_revision("scope", settings)
    )
    opts, runtime, invalid = projects.saved_run("scope", settings, request, "unified")
    assert not invalid and runtime is not None
    plan = RunPlan("scope", request, opts, runtime, False, None)
    progress = plan.progress({}, lambda: settings, lambda _: None)
    sent = Mock(side_effect=AssertionError("unexpected dispatch"))

    def prepare(value):
        def change(*args, **kwargs):
            settings["ai_enabled"] = False
            return value

        return change

    if provider == "bedrock":
        client = SimpleNamespace(count_tokens=sent, converse=sent)
        runtime.session = SimpleNamespace(client=prepare(client))
    elif provider == "openai":
        monkeypatch.setattr(providers, "_openai_key", prepare("synthetic"))
        monkeypatch.setattr(providers, "api_request", sent)
    else:
        monkeypatch.setattr(codex_cli, "login", prepare("codex.exe"))
        monkeypatch.setattr(codex_cli.subprocess, "Popen", sent)

    def converse(data, active):
        active.converse(
            modelId="sample",
            messages=[{"content": [{"text": "sample"}]}],
            inferenceConfig={"maxTokens": 10},
        )

    monkeypatch.setattr(cloud, "enrich", converse)
    with pytest.raises(SelectionChanged):
        cloud.execute({"nodes": {}}, opts, runtime, progress=progress)
    sent.assert_not_called()
    assert runtime.calls == 0


def test_codex_does_not_write_prompt_if_process_started_after_change(monkeypatch):
    runtime = Options(ai=True, provider="codex").check("unified")
    process = MagicMock()
    process.poll.return_value = None
    process.communicate.return_value = (b"", None)

    def start(*args, **kwargs):
        runtime.check_selection = changed
        return MagicMock(__enter__=Mock(return_value=process))

    monkeypatch.setattr(codex_cli, "login", lambda: "codex.exe")
    monkeypatch.setattr(codex_cli.subprocess, "Popen", start)
    with pytest.raises(SelectionChanged):
        codex_cli.infer(runtime, "synthetic", {})
    process.kill.assert_called_once()
    process.communicate.assert_called_once_with()
    assert runtime.calls == 0 and not runtime.usage.unknown


def test_model_switch_preserves_selection_check(monkeypatch):
    opts = Options(
        ai=True,
        provider="openai",
        openai_model="first",
        input_rate="1",
        output_rate="1",
        budget_usd="1",
    )
    runtime = opts.check("unified")
    second = opts.model_copy(update={"openai_model": "second"}).check("unified")
    runtime.switch = (2, second)
    models = InvestigationModels(runtime)
    monkeypatch.setattr(runtime, "converse", Mock(return_value={}))
    monkeypatch.setattr(providers, "_openai_key", lambda: "synthetic")
    send = Mock(side_effect=AssertionError("unexpected dispatch"))
    monkeypatch.setattr(providers, "api_request", send)
    models.converse(1, {}, messages=[], inferenceConfig={})
    runtime.check_selection = changed
    with pytest.raises(SelectionChanged):
        models.converse(
            2, {}, messages=[{"content": [{"text": "sample"}]}], inferenceConfig={"maxTokens": 10}
        )
    send.assert_not_called()


def test_observation_rechecks_settings_after_identity(monkeypatch):
    account = "1" * 12
    opts = Options(profile="synthetic", region="us-east-1", account=account)
    progress = SimpleNamespace(check=lambda: None, check_selection=lambda: None)

    def identity():
        progress.check_selection = changed
        return {"Account": account}

    api = Mock()
    api.get_caller_identity.side_effect = identity
    api.describe_instances.return_value = {"Reservations": []}
    session = Mock()
    session.client.return_value = api
    monkeypatch.setattr("boto3.Session", Mock(return_value=session))
    with pytest.raises(SelectionChanged):
        observe(opts, "AWS::EC2::Instance", "synthetic", progress)
    api.describe_instances.assert_not_called()
