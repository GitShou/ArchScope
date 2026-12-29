"""Regression checks for job recovery, cache controls and per-file syntax reuse."""

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import analysis_cache, cloud, web


def open_ui(root):
    server = web.create_app(root, None, root / "runs.db", 8765, root, deployment="unified")
    app = TestClient(server, base_url="http://127.0.0.1:8765")
    app.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', app.get("/").text)[1]
    return app


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("unexpected AWS")))
    (tmp_path / "orders.yml").write_text("Resources:\n  Orders:\n    Type: AWS::S3::Bucket\n")
    return open_ui(tmp_path)


def finish(ui, key, api="/api/"):
    for _ in range(400):
        state = ui.get(api + "jobs/" + key).raise_for_status().json()
        if state["status"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("worker did not finish")


def run(ui, payload=None, api="/api/"):
    key = ui.post(api + "jobs", json=payload or {}).raise_for_status().json()["job"]
    state = finish(ui, key, api)
    assert state["status"] == "completed", state
    return state, ui.get(api + "runs/" + str(state["run"])).raise_for_status().json()


def cancel(ui, monkeypatch, options=None, api="/api/", check=None):
    entered, release = Event(), Event()
    original = web.execute

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(8)
        return original(*args, **kwargs)

    with monkeypatch.context() as p:
        p.setattr(web, "execute", pause)
        key = ui.post(api + "jobs", json=options or {}).raise_for_status().json()["job"]
        try:
            assert entered.wait(5)
            if check:
                check(key)
            ui.post(api + "jobs/" + key + "/cancel").raise_for_status()
        finally:
            release.set()
        state = finish(ui, key, api)
    assert state["status"] == "cancelled", state
    return key


def test_restart_after_process_exit_does_not_start_work(ui, tmp_path):
    # Exit only the child process just after its job was accepted. This
    # exercises OS lease recovery and the on-disk running state together.
    crash = """
import os,re,sys,time
from pathlib import Path
from fastapi.testclient import TestClient
from archscope import web
root=Path(sys.argv[1])
app=web.create_app(root,None,root/'runs.db',8765,root,deployment='unified')
with TestClient(app,base_url='http://127.0.0.1:8765') as c:
    c.headers['X-Archscope']=re.search('name="session" content="(.*?)"',c.get('/').text)[1]
    web.execute=lambda *args,**kwargs:os._exit(42)
    c.post('/api/jobs',json={'mode':'local'}).raise_for_status()
    time.sleep(8)
"""
    exit_code = subprocess.run(
        [sys.executable, "-B", "-c", crash, str(tmp_path)],
        timeout=45,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env={**os.environ, "PYTHONPATH": str(Path(web.__file__).resolve().parents[1])},
    ).returncode
    assert exit_code == 42
    ui = open_ui(tmp_path)
    state = ui.get("/api/jobs").json()
    assert state["status"] == "cancelled" and state["restored"] and state["resumable"]
    assert state["code"] == "SERVER_RESTART"
    assert not ui.get("/api/runs").json()["runs"]
    new = ui.post(f"/api/jobs/{state['job']}/resume").raise_for_status().json()["job"]
    assert finish(ui, new)["status"] == "completed"
    other = open_ui(tmp_path)
    assert other.get("/api/jobs").json()["job"] == new
    records = other.get("/api/jobs/log").json()["events"]
    assert [r["status"] for r in records] == ["completed", "cancelled"]
    assert records[0]["run"] == other.get("/api/runs").json()["runs"][0]["id"]


def test_active_worker_cannot_be_reclaimed_or_cleared(ui, tmp_path, monkeypatch):
    def verify(key):
        assert ui.delete("/api/cache").status_code == 409
        other = open_ui(tmp_path)
        assert other.post(f"/api/jobs/{key}/resume").status_code == 409
        assert other.post("/api/jobs", json={}).status_code == 409
        events = other.get("/api/jobs/log").json()["events"]
        assert events[0]["status"] == "running"

    cancel(ui, monkeypatch, check=verify)
    assert ui.delete("/api/cache").raise_for_status().json()["files"] == 0


def test_active_log_tracks_the_current_phase_without_action_details(ui, monkeypatch):
    entered, release = Event(), Event()

    def pause(data, opts, runtime, sources, progress, **kwargs):
        progress.stage = "AWS PRIVATE_TEST_MARKER"
        entered.set()
        assert release.wait(8)

    monkeypatch.setattr(web, "execute", pause)
    key = ui.post("/api/jobs").raise_for_status().json()["job"]
    try:
        assert entered.wait(5)
        event = ui.get("/api/jobs/log").raise_for_status().json()["events"][0]
        assert event["job"] == key and event["status"] == "running"
        assert event["stage"] == "AWS 構成取得"
        assert "PRIVATE_TEST_MARKER" not in str(event)
    finally:
        release.set()
        finish(ui, key)


@pytest.mark.parametrize(
    "options",
    [
        {"cfn_inputs": {"x": {"parameters": {"Private": "PRIVATE_TEST_MARKER"}}}},
        {
            "mode": "inventory",
            "profile": "PRIVATE_TEST_MARKER",
            "account": "1" * 12,
            "region": "us-east-1",
        },
        {"ai": True, "provider": "mock", "instruction": "PRIVATE_TEST_MARKER"},
    ],
)
def test_recovery_never_replays_inputs_or_external_work(ui, tmp_path, monkeypatch, options):
    key = cancel(ui, monkeypatch, options)
    other = open_ui(tmp_path)
    state = other.get("/api/jobs").json()
    assert state["restored"] and not state["resumable"]
    assert other.post(f"/api/jobs/{key}/resume").status_code == 409
    assert "PRIVATE_TEST_MARKER" not in other.get("/api/jobs/log").text
    with closing(sqlite3.connect(tmp_path / "runs.db")) as conn:
        assert "PRIVATE_TEST_MARKER" not in str(
            conn.execute("SELECT * FROM analysis_jobs").fetchall()
        )


def test_restart_requires_same_registration_and_keeps_verification_off(ui, tmp_path, monkeypatch):
    (tmp_path / "site").mkdir()
    (tmp_path / "other").mkdir()
    for path in ("site", "other"):
        (tmp_path / path / "a.yml").write_text("Resources:\n  Bucket:\n    Type: AWS::S3::Bucket")

    def register(folder):
        ui.post(
            "/api/projects",
            json={
                "id": "demo",
                "repositories": [{"id": "web", "path": folder}],
                "aws": {
                    "enabled": True,
                    "profile": "team",
                    "region": "us-east-1",
                    "account": "1" * 12,
                },
            },
        ).raise_for_status()

    register("site")
    api = "/p/demo/api/"
    cfn = {"cfn_inputs": {"x": {"parameters": {"Private": "PRIVATE_TEST_MARKER"}}}}
    private_key = cancel(ui, monkeypatch, cfn, api)
    assert ui.get(api + "jobs/" + private_key).json()["resumable"]
    key = cancel(ui, monkeypatch, api=api)
    again = open_ui(tmp_path)
    assert not again.get(api + "jobs/" + private_key).json()["resumable"]
    new = again.post(api + "jobs/" + key + "/resume").raise_for_status().json()["job"]
    assert finish(again, new, api)["status"] == "completed"
    register("other")
    assert not ui.get(api + "jobs/" + private_key).json()["resumable"]
    assert ui.post(api + "jobs/" + private_key + "/resume").status_code == 409
    for client in (ui, again, open_ui(tmp_path)):
        assert not client.get(api + "jobs/" + key).json()["resumable"]
        assert client.post(api + "jobs/" + key + "/resume").status_code == 409


def test_job_log_is_bounded_versioned_and_sanitized(ui, tmp_path, monkeypatch):
    monkeypatch.setattr(web, "execute", Mock(side_effect=RuntimeError("PRIVATE_TEST_MARKER")))
    for _ in range(21):
        key = ui.post("/api/jobs").json()["job"]
        assert finish(ui, key)["code"] == "JOB_FAILED"
    log = ui.get("/api/jobs/log").raise_for_status().json()["events"]
    assert len(log) == 20 and log[0]["job"] == key
    assert "PRIVATE_TEST_MARKER" not in str(log)
    with closing(sqlite3.connect(tmp_path / "runs.db")) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM analysis_jobs").fetchone()[0] == 20
        conn.execute(
            "UPDATE analysis_jobs SET event=? WHERE job=?",
            (json.dumps({"version": 2, "raw": "PRIVATE_TEST_MARKER"}), key),
        )
        for bad, (job, raw) in zip(
            [True, None, 2],
            conn.execute(
                "SELECT job,event FROM analysis_jobs WHERE job<>? LIMIT 3", (key,)
            ).fetchall(),
            strict=True,
        ):
            event = json.loads(raw)
            if bad is None:
                del event["version"]
            else:
                event["version"] = bad
            conn.execute("UPDATE analysis_jobs SET event=? WHERE job=?", (json.dumps(event), job))
    assert len(ui.get("/api/jobs/log").json()["events"]) == 16
    assert open_ui(tmp_path).get("/api/jobs/" + key).status_code == 404


def test_project_cache_clear_keeps_results_and_does_not_touch_other_projects(ui, tmp_path):
    for name in ("one", "two"):
        path = tmp_path / name
        path.mkdir()
        (path / "site.yml").write_text("Resources:\n  A:\n    Type: AWS::S3::Bucket")
        ui.post(
            "/api/projects", json={"id": name, "repositories": [{"id": "site", "path": name}]}
        ).raise_for_status()
        run(ui, api=f"/p/{name}/api/")
    assert ui.get("/p/one/api/cache").json()["graphs"] == 1
    assert ui.delete("/p/one/api/cache").json()["graphs"] == 0
    assert ui.get("/p/two/api/cache").json()["graphs"] == 1
    assert ui.get("/p/one/api/runs").json()["runs"]
    item = next(r for r in ui.get("/api/projects").json()["projects"] if r["id"] == "one")
    ui.delete("/api/projects/one?revision=" + item["revision"]).raise_for_status()
    with closing(sqlite3.connect(tmp_path / "runs.db")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM analysis_jobs").fetchone()[0] == 1


def test_manage_graph_file_and_inventory_caches(ui, monkeypatch):
    collect = Mock(
        return_value={"items": [], "calls": 1, "coverage": {"AWS::S3::Bucket": "complete"}}
    )
    monkeypatch.setattr(cloud, "collect", collect)
    payload = {
        "mode": "inventory",
        "region": "us-east-1",
        "account": "1" * 12,
        "profile": "example",
        "cache_minutes": 10,
    }
    run(ui, payload)
    state, data = run(ui, payload)
    assert state["reused"] and data["inventory"]["cached"]
    info = ui.get("/api/cache").json()
    assert info["graphs"] == 1 and info["inventories"] == 1 and info["files"]
    assert (
        0 < info["bytes"] <= info["limit_bytes"]
        and 0 < info["syntax_bytes"] <= info["syntax_limit_bytes"]
    )
    empty = ui.delete("/api/cache").json()
    assert all(empty[k] == 0 for k in ("graphs", "inventories", "files", "bytes", "syntax_bytes"))
    assert len(ui.get("/api/runs").json()["runs"]) == 2
    assert run(ui, payload)[0]["reused"] == 0 and collect.call_count == 2


def test_file_reuse_rebuilds_bindings_and_matches_full_result(ui, tmp_path, monkeypatch):
    (tmp_path / "main.tf").write_text('resource "aws_instance" "web" { instance_type=var.kind }\n')
    path = tmp_path / "vars.tf"
    path.write_text('variable "kind" { default="t3.micro" }')
    (tmp_path / "more.json").write_text('{"Resources":{"More":{"Type":"AWS::S3::Bucket"}}}')
    raw = "PRIVATE_TEST_MARKER"
    (tmp_path / "secret.yaml").write_text(
        f"Resources:\n  Function:\n    Type: AWS::Lambda::Function\n    Properties:\n      Environment:\n        Variables:\n          KEY: {raw}\n"
    )
    first, initial = run(ui)
    assert not first.get("iac_hits")
    path.write_text('variable "kind" { default="t3.large" }')
    seen = []
    original = web.execute

    def inspect(*args, **kw):
        seen.extend(analysis_cache.current.get().cache.syntax.values())
        return original(*args, **kw)

    monkeypatch.setattr(web, "execute", inspect)
    second, incremental = run(ui)
    assert second["iac_hits"] == 4 and second["reused"] == 0
    assert seen and raw.encode() not in b"".join(seen)
    assert initial["nodes"] != incremental["nodes"]
    ui.delete("/api/cache").raise_for_status()
    cold, full = run(ui)
    assert not cold.get("iac_hits")
    for key in ("nodes", "edges", "references", "diagnostics", "code_operations"):
        assert incremental[key] == full[key]
    path.unlink()
    edits, after = run(ui)
    assert edits["iac_hits"] == 4 and after["nodes"] != incremental["nodes"]


def test_duplicate_declaration_is_not_hidden_by_file_cache(ui, tmp_path):
    tf = 'resource "aws_instance" "web" {}'
    (tmp_path / "one.tf").write_text(tf)
    run(ui)
    (tmp_path / "two.tf").write_text(tf)
    _, data = run(ui)
    assert data["metadata"]["partial"] and any(
        x["code"] == "ROOT_SKIPPED" for x in data["diagnostics"]
    )


def test_tiny_cache_and_transformed_literals_fall_back(ui, tmp_path, monkeypatch):
    monkeypatch.setattr(analysis_cache, "MAX_SYNTAX_BYTES", 1)
    (tmp_path / "escaped.json").write_text(
        r'{"Resources":{"Q":{"Type":"AWS::SQS::Queue","Properties":{"QueueName":"a\u0042"}}}}'
    )
    run(ui)
    assert ui.get("/api/cache").json()["syntax_bytes"] == 0
    (tmp_path / "new.py").write_text("pass")
    state, data = run(ui)
    assert not state.get("iac_hits")
    assert any(node.get("physical_name") == "aB" for node in data["nodes"].values())


def test_start_record_failure_releases_project(ui, monkeypatch):
    from archscope.job_journal import Journal

    with monkeypatch.context() as scoped:
        scoped.setattr(
            Journal, "start", Mock(side_effect=sqlite3.OperationalError("PRIVATE_TEST_MARKER"))
        )
        result = ui.post("/api/jobs")
        assert result.status_code == 503 and "PRIVATE_TEST_MARKER" not in result.text
    key = ui.post("/api/jobs").raise_for_status().json()["job"]
    assert finish(ui, key)["status"] == "completed"


@pytest.mark.parametrize("first,second", [("jobs", "runs"), ("runs", "jobs"), ("runs", "runs")])
def test_sync_and_async_lease_the_same_project_across_servers(
    ui, tmp_path, monkeypatch, first, second
):
    from concurrent.futures import ThreadPoolExecutor

    other = """
import re,sys
from pathlib import Path
from fastapi.testclient import TestClient
from archscope import web
root=Path(sys.argv[1])
app=web.create_app(root,None,root/'runs.db',8765,root,deployment='unified')
with TestClient(app,base_url='http://127.0.0.1:8765') as c:
    c.headers['X-Archscope']=re.search('name="session" content="(.*?)"',c.get('/').text)[1]
    response=c.post('/api/'+sys.argv[2],json={'mode':'local'})
    assert response.status_code==409, response.status_code
"""
    entered, release = Event(), Event()
    original = web.execute

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(60)
        return original(*args, **kwargs)

    monkeypatch.setattr(web, "execute", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(ui.post, "/api/" + first, json={"mode": "local"})
        try:
            assert entered.wait(10)
            subprocess.run(
                [sys.executable, "-B", "-c", other, str(tmp_path), second],
                timeout=45,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env={**os.environ, "PYTHONPATH": str(Path(web.__file__).resolve().parents[1])},
            )
        finally:
            release.set()
        result = future.result().raise_for_status().json()
    if first == "jobs":
        assert finish(ui, result["job"])["status"] == "completed"
    assert len(ui.get("/api/runs").json()["runs"]) == 1
    # Both the process lease and the in-process lock must become available again.
    open_ui(tmp_path).post("/api/runs").raise_for_status()
