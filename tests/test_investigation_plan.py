import json
import re
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import web
from archscope.cloud import Options
from archscope.investigation_benchmark import compare, score
from archscope.investigation_plan import expand_candidates, make_plan
from archscope.providers import Adapter

CONFIG = {"ai": True, "provider": "mock", "investigation": True}
CF = """Resources:
  Store: {Type: AWS::DynamoDB::Table}
  Archive: {Type: AWS::DynamoDB::Table}
  Fn:
    Type: AWS::Lambda::Function
    Properties:
      Runtime: python3.12
      Handler: app.handler
      Environment:
        Variables:
          MAIN: !Ref Store
          ARCHIVE: !Ref Archive
"""
ENTRY = """from writer import Store
def handler(event, context):
    return Store().save(event)
"""
LIB = """import os
class Store:
    def save(self, event):
        return db.put_item(TableName=os.getenv("ARCHIVE") if event else os.environ["MAIN"],Item="PRIVATE")
"""


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("AWS")))


def ui(base, config=None):
    server = web.create_app(base, config, base / "test.sqlite", 8765, base, deployment="personal")
    api = TestClient(server, base_url="http://127.0.0.1:8765")
    api.headers.update(
        {"X-Archscope": re.search('name="session" content="(.*?)"', api.get("/").text)[1]}
    )
    return api


@pytest.fixture
def client(tmp_path):
    for file, text in [("infra.yaml", CF), ("app.py", ENTRY), ("writer.py", LIB)]:
        (tmp_path / file).write_text(text, encoding="utf8")
    with ui(tmp_path) as conn:
        yield conn


def scripted(monkeypatch, *, modify=None):
    prompts = []

    def answer(self, **kwargs):
        text = kwargs["messages"][0]["content"][0]["text"]
        payload = json.loads(text.rsplit("\n", 1)[1])
        prompts.append(text)
        assert not any(
            raw in text
            for raw in [
                "ARCHIVE",
                "PRIVATE",
                "writer.py",
                "infra.yaml",
                "app.py",
                "Store",
                "handler",
                "Fn#",
            ]
        )
        if modify:
            modify(payload)
        proposals = payload["eligible"] if not payload["available"] else []
        value = {"action": next(iter(payload["available"]), "stop"), "proposals": proposals}
        return {"output": {"message": {"content": [{"text": json.dumps(value)}]}}}

    monkeypatch.setattr(Adapter, "converse", answer)
    return prompts


def test_review_conflict_is_atomic_repeatable_and_local(client, monkeypatch):
    prompts = scripted(monkeypatch)
    preview = client.post("/api/preview", json=CONFIG).json()
    assert not prompts
    plan = preview["investigation"]
    assert len(plan["plan"]) == 2
    assert [p["status"] for p in plan["plan"]] == ["planned", "planned"]
    assert "source_digest" not in str(plan)
    assert "writer.py" in str(plan)
    run = {**CONFIG, "preview_digest": preview["preview_digest"]}
    assert client.post("/api/runs", json=run).is_success

    def read(n=1):
        return client.get(f"/api/runs/{n}").json()

    result = read()
    assert not any(
        k in str(result)
        for k in ("_source_bindings", "_omitted", "_issues", "PRIVATE", "symbol_hash")
    )
    assert len(prompts) == 3
    assert len(result["inferred"]) == 2
    assert all(x["confidence"] == "low" and not x["conflict_resolved"] for x in result["inferred"])
    assert result["investigation"]["conflicts"] == 1
    path = "/api/runs/1/review/"
    for i in range(2):
        response = client.put(path + str(i) + "?include_graph=true", json={"decision": "approved"})
        after = read()
        assert response.json() == after
        assert after["inferred"][i]["decision"] == "approved"
        assert after["inferred"][1 - i]["decision"] == "rejected"
        assert after["investigation"]["conflicts"] == 0
        assert not any(x["code"] == "conflict" for x in after["investigation"]["unresolved"])
        assert after["edges"] == result["edges"]
    assert client.post("/api/runs", json=run).is_success
    assert read(2)["inferred"][1]["decision"] == "approved"
    pending = {"decision": "pending"}
    assert client.put(path + "1", json=pending).json() == pending
    assert read()["investigation"]["conflicts"] == 1


def test_focus_cannot_disclose_unselected_candidates(client, monkeypatch):
    prompts = scripted(monkeypatch)
    pre = client.post("/api/preview", json=CONFIG).json()
    focus = pre["investigation"]["plan"][1]["to"]
    assert client.post(
        "/api/runs", json={**CONFIG, "focus": focus, "preview_digest": pre["preview_digest"]}
    ).is_success
    data = client.get("/api/runs/1").json()
    assert [r["to"] for r in data["inferred"]] == [focus]
    assert all('"e0"' not in p for p in prompts)
    assert len(data["investigation"]["plan"]) == 1


def test_recheck_related_after_model_and_before_dispatch(client, monkeypatch, tmp_path):
    helper = tmp_path / "writer.py"

    def modify(payload):
        if payload["eligible"]:
            helper.write_text("# changed")

    prompts = scripted(monkeypatch, modify=modify)
    digest = client.post("/api/preview", json=CONFIG).json()["preview_digest"]
    run = {**CONFIG, "preview_digest": digest}
    assert client.post("/api/runs", json=run).is_success
    data = client.get("/api/runs/1").json()
    assert not data["inferred"]
    assert data["investigation"]["reason"] == "source_changed"
    assert client.post("/api/runs", json=run).status_code == 422
    assert len(prompts) == 2


def test_mock_schedule_and_no_proposal(client):
    opts = {**CONFIG, "switch_round": 2, "switch_model": "offline-next"}
    pre = client.post("/api/preview", json=opts).json()
    assert client.post(
        "/api/runs", json={**opts, "preview_digest": pre["preview_digest"]}
    ).is_success
    data = client.get("/api/runs/1").json()
    assert not data["inferred"]
    assert [r["model"] for r in data["ai_usage"]["models"]] == ["offline", "offline-next"]
    assert {s["reason"] for s in data["investigation"]["plan"]} == {"no_proposal", "not_selected"}


def test_custom_repository_ids_are_resolved_without_directory_aliasing(tmp_path, monkeypatch):
    app, infra = tmp_path / "source-folder", tmp_path / "stack-folder"
    app.mkdir()
    infra.mkdir()
    (infra / "infra.yaml").write_text(CF)
    (app / "app.py").write_text(ENTRY)
    (app / "writer.py").write_text(LIB)
    project = tmp_path / "config.json"
    project.write_text(
        json.dumps(
            {
                "repositories": [
                    {"id": "backend", "path": app.name},
                    {"id": "deployment", "path": infra.name},
                ]
            }
        )
    )
    config = {**CONFIG, "review_relations": True, "rounds": 10}
    prompts = scripted(monkeypatch)
    with ui(tmp_path, project) as api:
        preview = api.post("/api/preview", json=config).json()
        actions = preview["investigation"]["plan"]
        assert any(s["operation"] == "AppDeployment" for s in actions)
        assert api.post(
            "/api/runs", json={**config, "preview_digest": preview["preview_digest"]}
        ).is_success
        data = api.get("/api/runs/1").json()
        assert data["investigation"]["reason"] == "complete"
        assert any(s["result"].get("cross_repository") for s in data["investigation"]["history"])
        assert "backend/" not in str(prompts) and "deployment/" not in str(prompts)
        assert any(i.get("review_edge") for i in data["inferred"])
        plain = api.post("/api/preview", json=CONFIG).json()
        assert not any(i["operation"].startswith("App") for i in plain["requests"])


def test_plan_omissions_and_static_precedence(tmp_path):
    rows = [
        dict(file="a.py", line=i, operation="PutItem", column=0, **{"from": "x", "to": "b"})
        for i in range(1, 41)
    ]
    data = {
        "nodes": {"x": {}, "b": {}},
        "edges": [],
        "candidates": rows,
        "diagnostics": [{"code": "TF_EXPRESSION_UNRESOLVED", "scope": "x"}],
        "code_operations": [
            {
                "from": "x",
                "to": "c",
                "operation": "PutItem",
                "source": {"file": "a.py", "operation_line": 1},
            }
        ],
    }
    expand_candidates(data, tmp_path, False)
    plan = make_plan(data, data["candidates"], 5)
    assert len(plan["plan"]) == 32 and plan["omitted"] == 7
    assert {"static_conflict", "TF_EXPRESSION_UNRESOLVED"} <= {
        i["code"] for i in plan["unresolved"]
    }


def test_fixed_truth_records_misses_false_positives_and_decision_costs():
    opts = Options(**CONFIG)
    result = compare(
        Path(__file__).resolve().parents[1] / "examples" / "ai-comparison", opts, "personal"
    )
    assert result["static"]["true_positive"] == 1
    assert result["static"]["unresolved"] == 4
    combined = result["combined"]
    assert (
        combined["true_positive"],
        combined["false_positive"],
        combined["false_negative"],
        combined["unresolved"],
    ) == (3, 1, 1, 1)
    assert combined["stop_reason"] == "complete" and combined["estimated_usd"] == "0"
    assert combined["simulation"] and combined["api_attempts"] == 0
    with pytest.raises(ValueError):
        score({("x", "y", "z")}, {"positive": [["a", "b", "op"]], "negative": []})


@pytest.mark.parametrize("repeat", [True, False])
def test_earlier_proposal_is_invalidated_by_late_file_change(client, monkeypatch, tmp_path, repeat):
    def reply(self, **kwargs):
        payload = json.loads(kwargs["messages"][0]["content"][0]["text"].rsplit("\n", 1)[1])
        picks = payload["eligible"][:1]
        if not payload["available"]:
            (tmp_path / "writer.py").write_text("# changed after earlier decision")
            if not repeat:
                picks = []
        value = {"action": next(iter(payload["available"]), "stop"), "proposals": picks}
        return {"output": {"message": {"content": [{"text": json.dumps(value)}]}}}

    monkeypatch.setattr(Adapter, "converse", reply)
    assert client.post("/api/runs", json=CONFIG).is_success
    data = client.get("/api/runs/1").json()
    assert data["investigation"]["reason"] == "source_changed"
    assert not data["inferred"]
    assert all(
        s["status"] == "blocked" and s["reason"] == "source_changed"
        for s in data["investigation"]["plan"]
    )


@pytest.mark.parametrize("focus,selected", [("", "x"), ("y", "y")])
def test_aws_action_identity_is_scoped_then_deduplicated(focus, selected, monkeypatch):
    from archscope.investigate import Progress, investigate

    scripted(monkeypatch)
    observe = Mock(return_value={"matches": 1})
    monkeypatch.setattr("archscope.investigate.observe", observe)
    data = {
        "nodes": {n: {"type": "AWS::EC2::Instance"} for n in ("x", "y")},
        "comparison": [{"node": n, "status": "present", "id": "PRIVATE"} for n in ("x", "y")],
        "inventory": {"calls": 2},
        "diagnostics": [],
    }
    opts = Options(**CONFIG, focus=focus)
    investigate(data, opts, opts.check("personal"), None, Progress())
    observe.assert_called_once()
    assert data["inventory"]["calls"] == 4
    assert [step["from"] for step in data["investigation"]["plan"]] == [selected]
