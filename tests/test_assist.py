import json
from unittest.mock import Mock

import pytest

from archscope.assist import assist, prepare, validate
from archscope.cli import main


def test_preview(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("archscope.aws.boto3.Session", Mock(side_effect=AssertionError))
    (tmp_path / "template.yaml").write_text("""Resources:
  Orders:
    Type: AWS::DynamoDB::Table
  Create:
    Type: AWS::Lambda::Function
    Properties:
      Handler: create_order.handler
      Environment:
        Variables:
          SECRET_TABLE: !Ref Orders
""")
    (tmp_path / "create_order.py").write_text(
        "def handler(event,ctx):\n    custom.put_item(Item='SECRET_TEST_123')\n"
    )
    args = [
        "generate",
        "--repo",
        str(tmp_path),
        "--preview",
        "--aws-account",
        "111111111111",
        "--region",
        "ap-northeast-1",
        "--output",
        str(tmp_path),
    ]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "SECRET" not in out and "Orders" not in out and "PutItem" in out
    assert not (tmp_path / "architecture.json").exists()


def test_cache(tmp_path):
    rows = [{"from": "private1", "to": "private2", "operation": "GetObject", "line": 12}]
    response = {"proposals": prepare(rows)}
    client = Mock()
    client.converse.return_value = {
        "output": {"message": {"content": [{"text": json.dumps(response)}]}},
        "usage": {"inputTokens": 20, "outputTokens": 10},
    }
    cache = tmp_path / "ai.sqlite"
    for model, calls in [("sonnet", 1), ("sonnet", 0), ("haiku", 1)]:
        results, usage = assist(rows, model, "region", cache, client=client)
        assert usage["calls"] == calls
        assert results[0]["assessment"] == "inferred"
    assert client.converse.call_count == 2
    assert "private" not in str(client.converse.call_args)
    assert b"private" not in cache.read_bytes()


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"proposals": "invalid"},
        {"proposals": [{"from": "fake"}]},
        {"proposals": [], "shell": "no"},
    ],
)
def test_reject(response):
    with pytest.raises(ValueError):
        validate(response, [])
