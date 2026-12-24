"""Migration fixtures contain only local synthetic data and simulated Git snapshots."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from archscope import git_source, project_scope, web
from archscope.limits import Ledger
from archscope.projects import Catalog, Project, Source, read_settings, store_settings


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    db = tmp_path / "history.sqlite"
    (tmp_path / "site").mkdir()
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", lambda *a, **kw: pytest.fail("AWS"))
    monkeypatch.setattr(git_source, "run_git", lambda *a, **kw: pytest.fail("Git"))
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY,scope,stamp,count,partial,data)")
        for table in ("layouts", "annotations", "reviews"):
            c.execute(f"CREATE TABLE {table}(scope,marker)")

    def make(mode="unified", picker=False):
        return Catalog(db, tmp_path, mode, allow_external=picker)

    return make


def scope(catalog, name):
    with closing(sqlite3.connect(catalog.db)) as conn:
        return catalog.scope(conn, name)


def add(catalog, name="orders"):
    catalog.save(Project(id=name, repositories=[Source(id="web", path="site")]))
    return scope(catalog, name)


def remove(catalog, name):
    row = next(r for r in catalog.overview() if r["id"] == name)
    catalog.delete(name, scope(catalog, name), row["revision"])


def test_migrate_preserves_generation_history_and_billing(catalog):
    old = {}
    for mode, amount in (("company", "1.40"), ("personal", "2.50")):
        before = catalog(mode)
        add(before)
        if mode == "personal":
            remove(before, "orders")
            add(before)
        original = scope(before, "orders")
        old[mode] = original
        with closing(sqlite3.connect(before.db)) as c, c:
            c.execute(
                "INSERT INTO runs(scope,stamp,count,partial,data) VALUES(?,?,1,0,'{}')",
                (original, mode),
            )
            for table in ("layouts", "annotations", "reviews"):
                c.execute(f"INSERT INTO {table} VALUES(?,?)", (original, mode))
            store_settings(c, original, {"profile": mode})
        Ledger(before.db, project_scope.registered_budget(before.key, "orders")).update(
            Decimal(amount)
        )
    unified = catalog()
    assert list(unified.rows()) == ["orders", "orders-personal"]
    assert unified.migration_report()["backup"]
    report = {r["environment"]: r for r in unified.migration_report()["projects"]}
    for row in unified.overview():
        name = row["id"]
        mode = row["aws"]["profile"]
        assert scope(unified, name) == old[mode]
        assert row["summary"]["latest"]["stamp"] == mode
        assert report[mode]["runs"] == report[mode]["layouts"] == 1
        assert report[mode]["id"] == name
        assert report[mode]["conflict"]
        assert (
            Ledger(unified.db, unified.budget_scope(name)).update(0)[1]
            == {"company": "1.40", "personal": "2.50"}[mode]
        )
    assert catalog().rows() == unified.rows()
    remove(unified, "orders-personal")
    assert not unified.active("orders-personal", old["personal"])
    fresh = add(unified, "orders-personal")
    assert fresh != old["personal"] and not unified.active("orders-personal", old["personal"])
    assert scope(catalog(), "orders-personal") == fresh
    assert not catalog("personal").rows()
    assert Ledger(unified.db, unified.budget_scope("orders-personal")).update(0)[1] == "2.50"
    with closing(sqlite3.connect(unified.db)) as c:
        assert not read_settings(c, fresh)
        for table in ("layouts", "annotations", "reviews"):
            assert c.execute(f"SELECT marker FROM {table}").fetchall() == [("company",)]
        assert c.execute("SELECT count(*) FROM monthly").fetchone()[0] == 2


def test_catalogs_remain_separate_and_names_are_deterministic(catalog):
    name = "a" * 60
    for mode in ("company", "personal"):
        add(catalog(mode), name)
        add(catalog(mode), "orders")
        add(catalog(mode, True), "picker")
    add(catalog("company"), "orders-personal")
    unified = catalog()
    expected = list(unified.rows())
    assert len(expected) == 5 and "orders-personal-2" in expected
    assert all(len(i) <= 60 for i in expected)
    assert list(catalog().rows()) == expected
    assert set(catalog(picker=True).rows()) == {"picker", "picker-personal"}
    assert set(catalog("personal").rows()) == {name, "orders"}
    assert set(catalog("company").rows()) == {name, "orders", "orders-personal"}
    first = add(unified, "new")
    assert "new" not in catalog("company").rows()
    assert "new" not in catalog("personal").rows()
    assert scope(catalog(), "new") == first
    assert unified.budget_scope("new") != unified.budget_scope("orders")
    remove(unified, "new")
    assert add(unified, "new") != first


def test_old_git_snapshot_can_be_read_and_duplicated_without_fetch(catalog, monkeypatch):
    old = catalog("personal")

    def snapshot(root, *args, **kwargs):
        assert root == old.remote
        folder = root / "private" / ("a" * 40)
        folder.mkdir(parents=True, exist_ok=True)
        return folder, "a" * 40

    source = Source(id="web", url="https://github.com/demo/example", github_private=True)
    with monkeypatch.context() as patch:
        patch.setattr(git_source, "sync", snapshot)
        old.save(Project(id="demo", repositories=[source]))
    new = catalog()
    new.duplicate("demo", "copy", new.overview()[0]["revision"])
    for name in ("demo", "copy"):
        items = new.sources(name, scope(new, name))
        assert new.resolve(items, project=name) == {"web": old.remote / "private" / ("a" * 40)}
    assert new.budget_scope("demo") != new.budget_scope("copy")
    with pytest.raises(HTTPException):
        new.duplicate("demo", "copy", new.overview()[0]["revision"])


def test_backup_before_switch_and_recover_after_failure(catalog, monkeypatch):
    from archscope import migration

    old = catalog("company")
    original = add(old)
    with monkeypatch.context() as patch:
        patch.setattr(migration, "backup", Mock(side_effect=OSError("disk full")))
        with pytest.raises(OSError):
            catalog()
    assert scope(catalog("company"), "orders") == original
    new = catalog()
    backups = list(new.db.parent.glob("*.pre-unified-*.bak"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as c:
        assert c.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert c.execute("SELECT workspace,name FROM projects").fetchall() == [(old.key, "orders")]
        assert not c.execute("SELECT name FROM sqlite_master WHERE name='project_refs'").fetchone()
    assert scope(catalog(), "orders") == original
    assert list(new.db.parent.glob("*.pre-unified-*.bak")) == backups


@pytest.mark.parametrize("corrupt", ["projects", "preferences"])
def test_malformed_legacy_metadata_does_not_publish_partial_index(catalog, corrupt):
    old = catalog("company")
    current = add(old)
    with closing(sqlite3.connect(old.db)) as c, c:
        if corrupt == "projects":
            c.execute("INSERT INTO projects VALUES(?,?,?)", (old.key, "bad", json.dumps({})))
        else:
            store_settings(c, current, [])
    with pytest.raises(ValueError):
        catalog()
    with closing(sqlite3.connect(old.db)) as c:
        assert c.execute("SELECT count(*) FROM projects").fetchone()[0] == (
            2 if corrupt == "projects" else 1
        )
        assert not c.execute("SELECT name FROM sqlite_master WHERE name='project_refs'").fetchone()


def test_reusing_deleted_name_stays_in_new_workspace_without_resetting_budget(catalog):
    old = catalog("personal")
    original = add(old)
    Ledger(old.db, old.budget_scope("orders")).update(Decimal("3.45"))
    remove(old, "orders")
    new = catalog()
    fresh = add(new)
    assert original != fresh and not old.rows()
    assert Ledger(new.db, new.budget_scope("orders")).update(0)[1] == "3.45"
    assert list(catalog().rows()) == ["orders"]
    with pytest.raises(HTTPException) as error:
        add(old)
    assert error.value.status_code == 409
    assert scope(catalog(), "orders") == fresh


def test_legacy_creation_cannot_share_a_reassigned_ledger(catalog):
    old = catalog("personal")
    add(old)
    new = catalog()
    remove(new, "orders")
    add(new)
    add(old, "other")
    for source in (old, catalog("personal")):
        with pytest.raises(HTTPException) as error:
            add(source)
        assert error.value.status_code == 409
        with pytest.raises(HTTPException) as duplicate:
            source.duplicate("other", "orders", source.overview()[0]["revision"])
        assert duplicate.value.status_code == 409
    current = catalog()
    assert set(current.rows()) == {"orders", "other"}
    assert current.budget_scope("orders") != current.budget_scope("other")


def test_legacy_writer_bypassing_reservation_cannot_publish_two_ledger_owners(catalog):
    old = catalog("company")
    add(old)
    new = catalog()
    remove(new, "orders")
    add(new)
    with closing(sqlite3.connect(old.db)) as c, c:
        c.execute(
            "INSERT INTO projects VALUES(?,?,?)",
            (old.key, "orders", json.dumps(new.rows()["orders"])),
        )
    with pytest.raises(ValueError, match="台帳"):
        catalog()
    with closing(sqlite3.connect(old.db)) as c:
        assert c.execute("SELECT COUNT(*) FROM project_refs").fetchone()[0] == 1


def test_web_preserves_edit_keys_across_aliases_and_honours_lock(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", lambda *a, **kw: pytest.fail("AWS"))
    monkeypatch.setattr(git_source, "sync", lambda *a, **kw: pytest.fail("Git"))
    (tmp_path / "site").mkdir()

    def browser(env=None):
        return TestClient(
            web.create_app(
                tmp_path,
                None,
                tmp_path / "history.sqlite",
                8765,
                tmp_path,
                deployment=env,
                launcher=True,
                parent_token="offline",
            ),
            base_url="http://127.0.0.1:8765",
            headers={"X-Archscope": "offline"},
        )

    keys = {}
    for env in ("company", "personal"):
        client = browser(env)
        assert client.post(
            "/api/projects", json={"id": "app", "repositories": [{"id": "web", "path": "site"}]}
        ).is_success
        keys[env] = client.get("/p/app/api/runs").json()["view_key"]
        assert client.put(
            "/p/app/api/edits",
            json={
                "view_key": keys[env],
                "mode": 1,
                "version": 1,
                "repository": "web",
                "instances": False,
                "revision": 0,
                "edit": {"hidden": [env], "muted": [], "added": [], "pins": {}},
            },
        ).is_success
    assert keys["personal"] != keys["company"]
    for _ in range(2):
        client = browser()
        meta = client.get("/api/projects").json()
        assert meta["migration"]["backup"]
        assert len({r["project_uid"] for r in meta["projects"]}) == 2
        for env, name in (("company", "app"), ("personal", "app-personal")):
            data = client.get(f"/p/{name}/api/edits?mode=1&repository=web").json()
            assert data["view_key"] == keys[env] and data["edit"]["hidden"] == [env]
    monkeypatch.setenv("ARCHSCOPE_ENVIRONMENT", "personal")
    client = browser()
    meta = client.get("/api/projects").json()
    assert "migration" not in meta and not meta["gitlab"]
    assert [p["id"] for p in meta["projects"]] == ["app"]
    assert client.get("/p/app/api/runs").json()["view_key"] == keys["personal"]
    assert client.get("/p/app-personal/api/runs").status_code == 404


def test_gitlab_added_after_migration_is_not_exposed_by_personal_lock(catalog, monkeypatch):
    personal = catalog("personal")
    old = add(personal)
    unified = catalog()
    monkeypatch.setenv("ARCHSCOPE_GITLAB_URL", "https://git.example.test")

    def snapshot(root, *args, **kwargs):
        folder = root / "gitlab" / ("a" * 40)
        folder.mkdir(parents=True, exist_ok=True)
        return folder, "a" * 40

    monkeypatch.setattr(git_source, "sync", snapshot)
    unified.save(
        Project(
            id="orders",
            repositories=[
                Source(id="web", path="site"),
                Source(id="api", gitlab=True, url="https://git.example.test/group/api.git"),
            ],
        )
    )
    assert len(unified.rows()["orders"]) == 2
    assert not personal.rows() and not personal.overview()
    assert not personal.active("orders", old)
    with pytest.raises(HTTPException):
        personal.sources("orders", old)


def test_renamed_project_keeps_node_ids_when_reanalyzed(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("AWS")))
    monkeypatch.setattr(git_source, "run_git", Mock(side_effect=AssertionError("Git")))
    site = tmp_path / "site"
    site.mkdir()
    (site / "a.yaml").write_text("Resources: {Bucket: {Type: AWS::S3::Bucket}}")
    (site / "Dockerfile").write_text("FROM node AS build\nFROM build\n")
    db = tmp_path / "history.sqlite"
    for mode in ("company", "personal"):
        add(Catalog(db, tmp_path, mode))

    def run(env, name):
        app = web.create_app(
            tmp_path, None, db, 8765, tmp_path, deployment=env, launcher=True, parent_token="local"
        )
        with TestClient(
            app, base_url="http://127.0.0.1:8765", headers={"X-Archscope": "local"}
        ) as client:
            url = f"/p/{name}/api/runs"
            run_id = client.post(url, json={"mode": "offline"}).raise_for_status().json()["id"]
            graph = client.get(f"{url}/{run_id}").raise_for_status().json()
            return set(graph["nodes"]), {edge["id"] for edge in graph["edges"]}

    before = run("personal", "orders")
    assert len(before[0]) == 3 and before[1]
    assert run(None, "orders-personal") == before
