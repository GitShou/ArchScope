"""Portable defaults and relocation, with no external AWS or Git connections."""

import os
import re
import shutil
import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import bedrock, data_paths, git_source, web
from archscope.limits import Ledger
from archscope.projects import Catalog


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(data_paths, "_portable", None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", lambda *a, **kw: pytest.fail("AWS access"))
    monkeypatch.setattr(git_source, "sync", lambda *a, **kw: pytest.fail("Git access"))
    monkeypatch.chdir(tmp_path)


def launch(folder, monkeypatch, *args):
    data_paths.configure_portable(folder / "data")
    dist = folder / "static"
    dist.mkdir(exist_ok=True)
    for name in ("app.js", "app.css"):
        (dist / name).touch()
    monkeypatch.setattr(web, "__file__", str(folder / "web.py"))
    monkeypatch.setattr(sys, "argv", ["ArchScope.exe", *map(str, args)])
    apps = []
    monkeypatch.setattr(web.uvicorn.Server, "run", lambda server: apps.append(server.config.app))
    web.main()
    c = TestClient(apps[0], base_url="http://127.0.0.1:8765")
    c.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', c.get("/").text)[1]
    return c


def test_move_data_preserves_project_history_cache_and_ledger(tmp_path, monkeypatch):
    original = tmp_path / "版1"
    original.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    template = "Resources:\n  Documents:\n    Type: AWS::S3::Bucket"
    (external / "main.yaml").write_text(template)

    def snapshot(root, *args, **kwargs):
        assert root.parent == original / "data" / "sources"
        folder = root / "private" / ("a" * 40)
        folder.mkdir(parents=True)
        (folder / "git.yaml").write_text(template)
        return folder, "a" * 40

    item = {
        "id": "orders",
        "repositories": [
            {"id": "app", "path": str(external)},
            {"id": "git", "url": "https://github.com/demo/example"},
        ],
    }
    runs = "/p/orders/api/runs"
    with launch(original, monkeypatch) as c:
        assert c.get("/api/projects").json()["workspace"] == str(original)
        with monkeypatch.context() as patch:
            patch.setattr(git_source, "sync", snapshot)
            assert c.post("/api/projects", json=item).is_success
        assert c.put("/p/orders/api/preferences", json={"limit": 75}).is_success
        assert c.post(runs).is_success
        project = c.get("/api/projects").json()["projects"][0]
        first = c.get(runs).json()
        assert first["runs"][0]["count"] == 2
    db = original / "data" / "history.sqlite"
    key = Catalog(db, original, "unified", allow_external=True).budget_scope("orders")
    Ledger(db, key).update(Decimal("1.25"))

    updated = tmp_path / "別の版 2"
    shutil.copytree(original / "data", updated / "data")
    with launch(updated, monkeypatch) as c:
        assert c.get("/api/projects").json()["projects"][0] == project
        assert c.get(runs).json() == first
        defaults = c.get("/p/orders/api/defaults").json()
        assert defaults["month_total"] == "1.25"
        assert defaults["saved"]["limit"] == 75
        assert c.post(runs).is_success
        assert c.get(runs).json()["runs"][0]["count"] == 2
    assert not (tmp_path / "profile").exists()


def test_default_picker_is_isolated_from_other_copies_and_explicit_scopes(tmp_path, monkeypatch):
    keys = set()
    (tmp_path / "other").mkdir()
    for name in ("new", "another"):
        folder = tmp_path / name
        repo = folder / "repo"
        repo.mkdir(parents=True)
        with launch(folder, monkeypatch) as c:
            source = {"id": "demo", "repositories": [{"id": "main", "path": "repo"}]}
            assert c.post("/api/projects", json=source).is_success
            keys.add(c.get("/p/demo/api/runs").json()["view_key"])
        with launch(folder, monkeypatch, "--workspace", folder) as c:
            assert not c.get("/api/projects").json()["projects"]
            source["repositories"][0]["path"] = str(tmp_path / "other")
            assert c.post("/api/projects", json=source).status_code == 422
        with launch(folder, monkeypatch, "--repo", repo) as c:
            assert c.get("/api/runs").json()["repo"] == "repo"
            assert not c.get("/api/projects").json()["projects"]
        db = tmp_path / "custom.sqlite"
        with launch(folder, monkeypatch, "--db", db) as c:
            assert not c.get("/api/projects").json()["projects"]
        assert db.is_file()
    assert len(keys) == 2
    assert not (tmp_path / "profile").exists()


def test_cache_follows_portable_without_redirecting_external_tools(tmp_path, monkeypatch):
    assert data_paths.data_dir() == tmp_path / "profile" / "ArchScope"
    assert data_paths.launcher_root() == tmp_path
    folder = tmp_path / "portable"
    folder.mkdir()
    data_paths.configure_portable(folder / "data")
    assert not (folder / "data").exists()
    stub = Mock(return_value=([], {}))
    monkeypatch.setattr(bedrock, "assist", stub)
    bedrock.enrich({"candidates": []}, Mock())
    assert stub.call_args.args[3] == folder / "data" / "assist.sqlite"
    assert os.environ["LOCALAPPDATA"] == str(tmp_path / "profile")


@pytest.mark.parametrize("damage", ["DELETE FROM", "UPDATE"])
def test_damaged_or_newer_portable_identity_is_not_replaced(tmp_path, damage):
    folder = tmp_path / "data"
    folder.mkdir()
    data_paths.configure_portable(folder)
    db = folder / "history.sqlite"
    Catalog(db, tmp_path, "unified", allow_external=True)
    with closing(sqlite3.connect(db)) as c, c:
        if damage == "UPDATE":
            c.execute("UPDATE portable_workspace SET version=2")
        else:
            c.execute("DELETE FROM portable_workspace")
    with pytest.raises(ValueError, match="Invalid portable workspace"):
        Catalog(db, tmp_path, "unified", allow_external=True)


def test_redirected_portable_storage_is_rejected(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    monkeypatch.setattr(type(folder), "is_junction", lambda path: path == folder / "sources")
    with pytest.raises(OSError):
        data_paths.configure_portable(folder)


def test_local_inputs_cannot_include_the_portable_runtime_or_stored_projects(tmp_path, monkeypatch):
    folder = tmp_path / "portable"
    cached = folder / "data/sources/other"
    cached.mkdir(parents=True)
    (folder / "_internal").mkdir()
    (folder / "local").mkdir()
    with launch(folder, monkeypatch) as c:
        for path in (tmp_path, folder, folder / "_internal", cached):
            source = {"id": "demo", "repositories": [{"id": "main", "path": str(path)}]}
            response = c.post("/api/projects", json=source)
            assert response.status_code == 422
            with pytest.raises(ValueError, match="portable application"):
                web.analyze_project(path, None)
        source["repositories"][0]["path"] = "local"
        assert c.post("/api/projects", json=source).is_success
