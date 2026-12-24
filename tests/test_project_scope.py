"""Check persisted identifiers through the existing catalog and local Web API."""

import hashlib
import json
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from archscope import git_source, web
from archscope.limits import Ledger
from archscope.projects import Catalog


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", lambda *a, **kw: pytest.fail("AWS access"))
    monkeypatch.setattr(git_source, "sync", lambda *a, **kw: pytest.fail("Git access"))


def client(root, db, env, config=None, snapshot=None, mapping=None):
    app = web.create_app(
        root, config, db, 8765, root, snapshot, mapping, deployment=env, parent_token="test"
    )
    return TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Archscope": "test"})


@pytest.mark.parametrize("env", ["company", "personal"])
@pytest.mark.parametrize("picker", [False, True])
def test_workspace_and_git_snapshot_key(tmp_path, env, picker):
    nested = tmp_path / "見積"
    nested.mkdir()
    db = tmp_path / "history.sqlite"
    catalog = Catalog(db, nested / "..", env, allow_external=picker)
    expected = digest(("picker:" if picker else "") + env + str(tmp_path.resolve()))
    assert catalog.key == expected
    assert catalog.remote == tmp_path / "sources" / expected
    with closing(sqlite3.connect(db)) as conn:
        original = catalog.scope(conn, "app")
        assert original == f"registered:{expected}:app"
        conn.execute("INSERT INTO project_epochs VALUES(?, 'app', NULL)", (expected,))
        assert catalog.scope(conn, "app") == original + ":None"


@pytest.mark.parametrize("env", ["company", "personal"])
@pytest.mark.parametrize("configured", [False, True])
def test_direct_launch_preserves_old_history_and_ledger(tmp_path, env, configured):
    root = tmp_path / "注文"
    root.mkdir()
    db = tmp_path / "history.sqlite"
    inputs = (
        [root / p for p in ("config.yaml", "snapshot.json", "mapping.json")]
        if configured
        else [None] * 3
    )
    # Legacy JSON uses default escaping, separators and the string "None" for missing paths.
    scope = digest(json.dumps([str(root), *map(str, inputs)]))
    if env == "personal":
        scope = "personal:" + scope
    Ledger(db, scope).update(Decimal("1.25"))
    with client(root, db, env, *inputs) as c:
        with closing(sqlite3.connect(db)) as conn, conn:
            nodes = {"orders": {"type": "AWS::S3::Bucket"}}
            conn.execute(
                "INSERT INTO runs(scope,stamp,count,partial,data) VALUES(?, 'old', 1, 0, ?)",
                (scope, json.dumps({"nodes": nodes})),
            )
        history = c.get("/api/runs").json()
        assert history["view_key"] == digest(scope)
        assert [row["stamp"] for row in history["runs"]] == ["old"]
        run_id = history["runs"][0]["id"]
        assert c.get(f"/api/runs/{run_id}").json()["nodes"] == nodes
        assert c.get("/api/defaults").json()["month_total"] == "1.25"


def test_registration_epoch_is_not_a_billing_boundary(tmp_path):
    (tmp_path / "site").mkdir()
    db = tmp_path / "history.sqlite"
    registration = {"id": "app", "repositories": [{"id": "web", "path": "site"}]}
    base = "registered:" + digest("personal" + str(tmp_path.resolve())) + ":app"
    Ledger(db, base).update(Decimal("2.30"))
    with client(tmp_path, db, "personal") as c:
        old_view = None
        for suffix in ("", ":1", ":2"):
            assert c.post("/api/projects", json=registration).is_success
            runs = c.get("/p/app/api/runs").json()
            assert runs["view_key"] == digest(base + suffix)
            assert c.get("/p/app/api/defaults").json()["month_total"] == "2.30"
            if old_view:
                stale = c.get("/p/app/api/runs", headers={"X-Archscope-View": old_view})
                assert stale.status_code == 409
            old_view = runs["view_key"]
            (project,) = c.get("/api/projects").json()["projects"]
            assert c.delete(
                "/api/projects/app", params={"revision": project["revision"]}
            ).is_success
