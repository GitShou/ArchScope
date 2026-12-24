import argparse
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError
from botocore.stub import Stubber

from archscope.bedrock import Runtime, endpoint, enrich, options

region = "ap-northeast-1"
url = f"https://vpce-012345abcdef-demo.bedrock-runtime.{region}.vpce.amazonaws.com"


def runtime(monkeypatch, limit="1"):
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", url)
    parser = argparse.ArgumentParser()
    options(parser, env="company")
    return Runtime(
        parser.parse_args(
            [
                "--bedrock-region",
                region,
                "--bedrock-model",
                "demo",
                "--budget-usd",
                limit,
                "--input-rate",
                "1",
                "--output-rate",
                "5",
            ]
        )
    )


@pytest.mark.parametrize(
    "bad",
    [
        "",
        url.replace("https", "http"),
        url.replace(region, "us-east-1"),
        url + "/api",
        url + ".evil.test",
        url.replace("bedrock-runtime", "bedrock"),
    ],
)
def test_invalid_endpoint(bad):
    with pytest.raises(ValueError):
        endpoint(bad, region)


def test_vpn_off(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    session = Mock()
    monkeypatch.setattr(boto3, "Session", session)
    api = session.return_value.client.return_value
    api.converse.side_effect = EndpointConnectionError(endpoint_url=url)
    result = {"candidates": [{"from": "x", "to": "y", "operation": "PutItem"}], "diagnostics": []}
    enrich(result, runtime(monkeypatch))
    session.return_value.client.assert_called_once()
    assert session.return_value.client.call_args.kwargs["endpoint_url"] == url
    assert result["diagnostics"][0]["code"] == "BEDROCK_SKIPPED"
    api.converse.assert_called_once()
    api.count_tokens.assert_not_called()


def test_real_sdk_no_network(monkeypatch):
    client = boto3.client(
        "bedrock-runtime",
        region_name=region,
        endpoint_url=url,
        aws_access_key_id="dummy",
        aws_secret_access_key="dummy",
    )
    session = Mock()
    monkeypatch.setattr(boto3, "Session", session)
    session.return_value.client.return_value = client
    with Stubber(client) as stub:
        stub.add_response(
            "converse",
            {
                "output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}},
                "stopReason": "end_turn",
                "usage": {"inputTokens": 30, "outputTokens": 2, "totalTokens": 32},
                "metrics": {"latencyMs": 1},
            },
        )
        reply = runtime(monkeypatch).converse(
            modelId="demo",
            messages=[{"role": "user", "content": [{"text": "example"}]}],
            inferenceConfig={"maxTokens": 1024},
        )
        assert reply["usage"]["totalTokens"] == 32
        stub.assert_no_pending_responses()


def test_budget(monkeypatch):
    session = Mock()
    monkeypatch.setattr(boto3, "Session", session)
    api = session.return_value.client.return_value
    api.count_tokens.side_effect = AssertionError("CountTokens disabled")
    with pytest.raises(ValueError, match="budget"):
        runtime(monkeypatch, "0.000001").converse(
            modelId="demo", messages=[], inferenceConfig={"maxTokens": 1024}
        )
    api.converse.assert_not_called()


def test_strict_mode(monkeypatch):
    session = Mock()
    monkeypatch.setattr(boto3, "Session", session)
    api = session.return_value.client.return_value
    api.count_tokens.side_effect = EndpointConnectionError(endpoint_url=url)
    rt = runtime(monkeypatch)
    rt.use_count_tokens = True
    with pytest.raises(EndpointConnectionError):
        rt.converse(modelId="demo", messages=[], inferenceConfig={"maxTokens": 1})
    api.count_tokens.assert_called_once()
    api.converse.assert_not_called()


def test_local_reservation(monkeypatch, tmp_path):
    from decimal import Decimal

    from archscope.limits import Ledger

    session = Mock()
    monkeypatch.setattr(boto3, "Session", session)
    api = session.return_value.client.return_value
    ledger = Ledger(tmp_path / "db", "project")
    rt = runtime(monkeypatch)
    rt.monthly = ledger, Decimal("0.0001")
    args = {
        "modelId": "demo",
        "messages": [{"role": "user", "content": [{"text": "確認"}]}],
        "inferenceConfig": {"maxTokens": 10},
    }
    with pytest.raises(ValueError, match="budget"):
        rt.converse(**args)
    api.converse.assert_not_called()
    assert rt.calls == 0
    rt = runtime(monkeypatch)
    rt.monthly = ledger, Decimal(1)
    api.converse.return_value = {"usage": {"inputTokens": 30, "outputTokens": 2}}
    rt.converse(**args)
    assert Decimal(ledger.update(0)[1]) == Decimal("0.00004")
    api.count_tokens.assert_not_called()
    api.converse.assert_called_once()


def test_standard_endpoint(monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", raising=False)
    parser = argparse.ArgumentParser()
    options(parser, env="company")
    args = parser.parse_args(
        [
            "--bedrock-region",
            region,
            "--bedrock-model",
            "demo",
            "--budget-usd",
            "1",
            "--input-rate",
            "1",
            "--output-rate",
            "1",
        ]
    )
    rt = Runtime(args)
    assert rt.url is None
    api = boto3.client(
        "bedrock-runtime",
        region_name=region,
        endpoint_url=rt.url,
        aws_access_key_id="dummy",
        aws_secret_access_key="dummy",
        config=__import__("botocore.config", fromlist=["Config"]).Config(
            ignore_configured_endpoint_urls=True
        ),
    )
    assert api.meta.endpoint_url == f"https://bedrock-runtime.{region}.amazonaws.com"


def test_override(monkeypatch):
    standard = f"https://bedrock-runtime.{region}.amazonaws.com"
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", standard)
    parser = argparse.ArgumentParser()
    options(parser, env="company")
    assert endpoint(parser.parse_args([]).bedrock_endpoint, region) == standard
    assert endpoint(parser.parse_args(["--bedrock-endpoint", url]).bedrock_endpoint, region) == url
