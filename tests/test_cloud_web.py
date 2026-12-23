import json
import re
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope.web import create_app

region = "ap-northeast-1"
vpce = f"https://vpce-012345abcdef-demo.bedrock-runtime.{region}.vpce.amazonaws.com"
aws = {
    "mode": "inventory",
    "region": region,
    "account": "111111111111",
    "profile": "example",
    "limit": 20,
}
ai = {
    "ai": True,
    "bedrock_model": "demo",
    "bedrock_region": region,
    "bedrock_endpoint": vpce,
    "input_rate": "1",
    "output_rate": "4",
    "budget_usd": "1",
}


@pytest.fixture
def ui(tmp_path, monkeypatch):
    (tmp_path / "template.yaml").write_text("""Resources:
  Orders:
    Type: AWS::DynamoDB::Table
  Create:
    Type: AWS::Lambda::Function
    Properties:
      Handler: create_order.handler
      Environment:
        Variables:
          TABLE_NAME: !Ref Orders
  Server:
    Type: AWS::EC2::Instance
    Properties:
      InstanceType: t3.medium
""")
    (tmp_path / "create_order.py").write_text(
        "def handler(event,ctx):\n    custom.put_item(Item='SECRET_TEST_123')\n"
    )
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", raising=False)
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("unexpected connection")))
    client = TestClient(
        create_app(tmp_path, None, tmp_path / "history.sqlite", 8765, tmp_path),
        base_url="http://127.0.0.1:8765",
    )
    token = re.search('name="session" content="(.*?)"', client.get("/").text)[1]
    client.headers.update({"x-archscope": token})
    return client


def test_preview(ui, monkeypatch):
    assert (
        ui.post("/api/preview", json={**ai, "bedrock_endpoint": ""}).json()["endpoint"]
        == "リージョン標準"
    )
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", vpce)
    assert ui.post("/api/preview", json={**ai, "bedrock_endpoint": ""}).json()["endpoint"] == vpce
    preview = ui.post("/api/preview", json={**ai, **aws}).json()
    assert len(preview["requests"]) == 1
    assert "SECRET_TEST_123" not in str(preview)
    assert not ui.get("/api/runs").json()["runs"]


@pytest.mark.parametrize(
    "opts",
    [
        {**aws, "account": "bad"},
        {**aws, "limit": 0},
        {**ai, "bedrock_endpoint": "https://other.test"},
        {**ai, "budget_usd": "0"},
        {"access_key": "dummy"},
    ],
)
def test_invalid(ui, opts):
    assert ui.post("/api/runs", json=opts).status_code == 422
    assert not ui.get("/api/runs").json()["runs"]


def test_aws_and_ai(ui, monkeypatch):
    opts = {**aws, **ai}
    preview = ui.post("/api/preview", json=opts).json()
    key = next(k for k in preview["nodes"] if k.endswith("#Server"))
    session = Mock()
    monkeypatch.setattr("boto3.Session", session)
    api = session.return_value.client.return_value
    api.count_tokens.return_value = {"inputTokens": 100}
    api.converse.return_value = {
        "output": {
            "message": {"content": [{"text": json.dumps({"proposals": preview["requests"]})}]}
        },
        "usage": {"inputTokens": 100, "outputTokens": 10},
    }
    collector = Mock(
        return_value={
            "items": [
                {
                    "id": "i-1",
                    "type": "AWS::EC2::Instance",
                    "properties": {"InstanceType": "t3.large"},
                }
            ],
            "coverage": {"AWS::EC2::Instance": "complete"},
        }
    )
    monkeypatch.setattr("archscope.cloud.collect", collector)
    result = ui.post("/api/runs", json={**opts, "mode": "verify", "mapping": {key: "i-1"}})
    assert result.status_code == 200
    data = ui.get("/api/runs/1").json()
    collector.assert_called_once_with("111111111111", region, "example", 20)
    assert any(row["status"] == "changed" for row in data["comparison"])
    assert data["inferred"][0]["operation"] == "PutItem"
    assert data["ai_usage"]["mode"] == "private"
    assert session.return_value.client.call_args.kwargs["endpoint_url"] == vpce
    assert vpce not in str(data)
    assert "SECRET_TEST_123" not in str(api.converse.call_args)
    assert ui.post("/api/runs").status_code == 200
    assert "inventory" not in ui.get("/api/runs/2").json()
    session.assert_called_once()


def test_annotations(ui):
    ui.post("/api/runs")
    old = ui.get("/api/runs/1").json()
    node = next(iter(old["nodes"]))
    edit = {"node": node, "label": "注文受付", "note": "メモ"}
    assert ui.put("/api/runs/1/annotation", json=edit).status_code == 200
    ui.post("/api/runs")
    assert ui.get("/api/runs/2").json()["nodes"][node]["annotation"]["label"] == "注文受付"
    assert ui.get("/api/diff/1/2").json() == []
    ui.put("/api/runs/2/annotation", json={"node": node, "label": "", "note": ""})
    assert ui.get("/api/runs/1").json() == old


def test_review(ui, tmp_path, monkeypatch):
    def fake(data, runtime):
        data["inferred"] = data.pop("candidates")
        data["ai_usage"] = {}

    monkeypatch.setattr("archscope.cloud.enrich", fake)

    def run():
        key = ui.post("/api/runs", json=ai).json()["id"]
        return ui.get(f"/api/runs/{key}").json()["inferred"][0]["decision"]

    assert run() == "pending"
    path = "/api/runs/1/review/0"
    assert ui.put(path, json={"decision": "approved"}).status_code == 200
    assert run() == "approved"
    assert ui.put(path, json={"decision": "rejected"}).status_code == 200
    assert run() == "rejected"
    file = tmp_path / "create_order.py"
    file.write_text(file.read_text().replace("custom.", "different."))
    assert run() == "pending"
    assert ui.put(path, json={"decision": "pending"}).status_code == 200
    assert ui.get("/api/runs/2").json()["inferred"][0]["decision"] == "pending"
    assert ui.put(path, json={"decision": "fake"}).status_code == 422
