"""Offline regression checks across preview, jobs and saved results."""

import json
import re
import sqlite3
import time
from contextlib import closing
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import cli, cloud, web, workspace
from archscope.providers import Adapter


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("unexpected AWS call")))
    (tmp_path / "template.yaml").write_text("""Resources:
  Orders:
    Type: AWS::DynamoDB::Table
  Create:
    Type: AWS::Lambda::Function
    Properties:
      Handler: app.handler
      Environment:
        Variables:
          NAME: !Ref Orders
""")
    (tmp_path / "app.py").write_text("def handler(): unknown.put_item(Item='example')")
    service = web.create_app(
        tmp_path, None, tmp_path / "db.sqlite", 8765, tmp_path, deployment="personal"
    )
    with TestClient(service, base_url="http://127.0.0.1:8765") as client:
        token = re.search('name="session" content="(.*?)"', client.get("/").text)[1]
        client.headers.update({"X-Archscope": token})
        yield client


def test_preview_changed(app, tmp_path, monkeypatch):
    opts = {"provider": "mock", "ai": True}
    preview = app.post("/api/preview", json=opts).json()
    assert preview["requests"][0]["operation"] == "PutItem"
    opts["preview_digest"] = preview["preview_digest"]
    execute = Mock(wraps=web.execute)
    monkeypatch.setattr(web, "execute", execute)
    (tmp_path / "app.py").write_text("def handler(): unknown.get_item(Key='example')")
    assert app.post("/api/runs", json=opts).status_code == 422
    execute.assert_not_called()
    opts["preview_digest"] = app.post("/api/preview", json=opts).json()["preview_digest"]
    assert app.post("/api/runs", json=opts).status_code == 200
    execute.assert_called_once()


def test_preview_detects_type_changes(app, monkeypatch, tmp_path):
    opts = {"mode": "inventory", "account": "111111111111", "region": "us-east-1"}
    opts["preview_digest"] = app.post("/api/preview", json=opts).json()["preview_digest"]
    path = tmp_path / "template.yaml"
    path.write_text(path.read_text().replace("AWS::DynamoDB::Table", "AWS::S3::Bucket"))
    outbound = Mock()
    monkeypatch.setattr(web, "execute", outbound)
    assert app.post("/api/runs", json=opts).status_code == 422
    outbound.assert_not_called()


def test_stale_stack_on_second_account_blocks_first_call(app, monkeypatch):
    call = Mock(side_effect=AssertionError("unexpected AWS call"))
    monkeypatch.setattr(cloud, "collect", call)
    opts = {
        "mode": "verify",
        "region": "us-east-1",
        "account": "111111111111",
        "additional": [
            {"account": "222222222222", "region": "us-east-1", "stacks": {"gone": "old"}}
        ],
    }
    response = app.post("/api/runs", json=opts)
    assert response.status_code == 422
    assert "プレビュー" in response.json()["detail"]
    call.assert_not_called()


def test_investigation_cancelled_is_partial(app, monkeypatch):
    assert app.post("/api/runs").is_success
    original = Adapter.converse

    def cancel(self, **kwargs):
        assert app.post("/api/cancel").json()["cancelled"]
        return original(self, **kwargs)

    monkeypatch.setattr(Adapter, "converse", cancel)
    options = {"ai": True, "provider": "mock", "investigation": True}
    key = app.post("/api/jobs", json=options).json()["job"]
    for _ in range(150):
        job = app.get("/api/jobs/" + key).json()
        if job["status"] != "running":
            break
        time.sleep(0.02)
    assert job["status"] == "cancelled" and not job["resumable"]
    assert job["run"] == 2
    assert app.get("/api/runs/2").json()["investigation"]["reason"] == "cancelled"
    assert [r["partial"] for r in app.get("/api/runs").json()["runs"]] == [1, 0]
    assert app.get("/api/diff/1/2").status_code == 409


def test_cancel_while_encoding_rolls_back(app, monkeypatch):
    encode = web.history.encode

    def cancelled(data):
        encoded = encode(data)
        assert app.post("/api/cancel").json()["cancelled"]
        return encoded

    monkeypatch.setattr(web.history, "encode", cancelled)
    assert app.post("/api/runs").status_code == 409
    assert app.get("/api/runs").json()["runs"] == []


def test_project_location_is_consistent(app, tmp_path, monkeypatch):
    def register(folder):
        item = {"id": "example", "repositories": [{"id": "repo", "path": folder}]}
        assert app.post("/api/projects", json=item).is_success

    for name in ["first", "second"]:
        path = tmp_path / name
        path.mkdir()
        (path / "app.yaml").write_text(f"Resources:\n  {name}:\n    Type: AWS::S3::Bucket")
    register("first")
    original = workspace.workspace

    def update(*args, **kwargs):
        graph = original(*args, **kwargs)
        register("second")
        return graph

    calls = []
    monkeypatch.setattr(workspace, "workspace", update)
    monkeypatch.setattr(web, "execute", lambda g, o, r, roots, p: calls.append(roots["repo"].name))
    for _ in range(2):
        assert app.post("/p/example/api/runs").is_success
    assert calls == ["first", "second"]


def test_legacy_history_and_unknown_versions(app, tmp_path):
    app.post("/api/runs").raise_for_status()
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as db:
        graph = json.loads(db.execute("SELECT data FROM runs").fetchone()[0])
        assert graph["metadata"].pop("schema_version") == 1
        legacy = json.dumps(graph)
        db.execute("UPDATE runs SET data=?", (legacy,))
        db.commit()
        assert app.get("/api/runs/1").json() == graph
        assert db.execute("SELECT data FROM runs").fetchone()[0] == legacy
        graph["metadata"]["schema_version"] = 999
        future = json.dumps(graph)
        db.execute("UPDATE runs SET data=?", (future,))
        db.commit()
        assert app.get("/api/runs/1").status_code == 409
        assert db.execute("SELECT data FROM runs").fetchone()[0] == future


@pytest.mark.parametrize("legacy_cancelled", [True, False])
def test_partial_history_cannot_be_compared_even_if_metadata_missing(
    app, tmp_path, legacy_cancelled
):
    app.post("/api/runs").raise_for_status()
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as db:
        graph = json.loads(db.execute("SELECT data FROM runs").fetchone()[0])
        graph.pop("metadata")
        if legacy_cancelled:
            graph["investigation"] = {"reason": "cancelled", "history": []}
        data = json.dumps(graph)
        db.execute("UPDATE runs SET partial=?,data=?", (int(not legacy_cancelled), data))
        db.commit()
        assert app.get("/api/diff/1/1").status_code == 409
        assert app.get("/api/runs/1").json()["metadata"]["partial"] is True
        assert db.execute("SELECT data FROM runs").fetchone()[0] == data


@pytest.mark.parametrize(
    "patch",
    [
        {"nodes": {"a": None}},
        {"inferred": [None]},
        {"edges": None},
        {"metadata": {"schema_version": True}},
        {
            "edges": [
                {"source_id": "a", "target_id": "b", "kind": "x", "status": "x", "operation": []}
            ]
        },
    ],
)
def test_invalid_history_preserved(app, tmp_path, patch):
    app.post("/api/runs").raise_for_status()
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as db:
        graph = json.loads(db.execute("SELECT data FROM runs").fetchone()[0])
        invalid = json.dumps({**graph, **patch})
        db.execute("UPDATE runs SET data=?", (invalid,))
        db.commit()
        assert app.get("/api/runs/1").status_code == 422
        assert db.execute("SELECT data FROM runs").fetchone()[0] == invalid


def test_job_diagnostic_excludes_raw_error(app, monkeypatch, caplog):
    marker = "SYNTHETIC_PRIVATE_DATA"
    monkeypatch.setattr(web, "execute", Mock(side_effect=sqlite3.OperationalError(marker)))
    key = app.post("/api/jobs").json()["job"]
    for _ in range(150):
        state = app.get("/api/jobs/" + key).json()
        if state["status"] == "failed" and "DATABASE_ERROR" in caplog.text:
            break
        time.sleep(0.02)
    assert state["code"] == "DATABASE_ERROR"
    assert key in caplog.text and "duration_ms" in caplog.text
    assert marker not in caplog.text and marker not in str(state)


def test_history_queries_do_not_scale_with_review_count(app, tmp_path, monkeypatch):
    app.post("/api/runs").raise_for_status()
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as db, db:
        graph = json.loads(db.execute("SELECT data FROM runs").fetchone()[0])
        graph["inferred"] = [{"operation": "GetItem", "line": i} for i in range(1000)]
        db.execute("UPDATE runs SET data=?", (json.dumps(graph),))
    assert app.put("/api/runs/1/review/999", json={"decision": "approved"}).is_success
    connect = sqlite3.connect
    queries = []

    def trace(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.set_trace_callback(lambda q: queries.append(q.split()[0]))
        return conn

    monkeypatch.setattr(sqlite3, "connect", trace)
    items = app.get("/api/runs/1").json()["inferred"]
    assert items[999]["decision"] == "approved" and items[0]["decision"] == "pending"
    assert queries.count("SELECT") <= 5
    queries.clear()
    assert app.get("/api/diff/1/1").json() == []
    assert queries.count("SELECT") <= 2


@pytest.mark.parametrize(
    "fault", ["missing", "bad_plan", "bad_address", "bad_account", "protected_output"]
)
def test_validate_before_inference(tmp_path, monkeypatch, fault):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    (tmp_path / "a.yaml").write_text("Resources:\n  A:\n    Type: AWS::S3::Bucket")
    args = [
        "generate",
        "--repo",
        str(tmp_path),
        "--output",
        str(tmp_path),
        "--environment",
        "personal",
        "--provider",
        "mock",
        "--ai",
        "assist",
    ]
    if fault == "protected_output":
        (tmp_path / "architecture.json").write_text("{}")
    else:
        args.extend(["--aws-account", "111111111111", "--region", "us-east-1"])
        if fault == "missing":
            args.extend(["--mapping", str(tmp_path / "missing.json")])
        if fault == "bad_plan":
            (tmp_path / "bad.json").write_text("{}")
            args.extend(["--plan-json", str(tmp_path / "bad.json")])
        if fault == "bad_address":
            item = {
                "type": "aws_instance",
                "mode": "managed",
                "address": 123,
                "values": {"id": "i"},
            }
            plan = {"planned_values": {"root_module": {"resources": [item]}}}
            (tmp_path / "plan.json").write_text(json.dumps(plan))
            args.extend(["--plan-json", str(tmp_path / "plan.json")])
        if fault == "bad_account":
            args[-3] = "invalid"
    enrich = Mock()
    collect = Mock(side_effect=AssertionError("unexpected AWS call"))
    monkeypatch.setattr(cli, "enrich", enrich)
    monkeypatch.setattr(cli, "record", Mock())
    monkeypatch.setattr(cli, "collect", collect)
    assert cli.main(args) in {1, 2}
    enrich.assert_not_called()
    collect.assert_not_called()
