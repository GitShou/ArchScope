"""Registered-project workflows with synthetic sources and no network."""

import re
import sqlite3
from contextlib import closing
from threading import Event

import pytest
from fastapi.testclient import TestClient

from archscope import git_source, web

ROOT = "/api/projects"
API = "/p/app/api/"
TARGET = {"enabled": True, "account": "123456789012", "region": "ap-northeast-1", "profile": "dev"}
LOCAL = {"id": "app", "repositories": [{"id": "web", "path": "site"}]}
EDIT = {
    "hidden": ["hidden"],
    "added": [{"a": "a", "b": "b", "label": "手動"}],
    "muted": [],
    "pins": {"b": {"x": 1, "y": 2}},
    "levels": {"3": {}},
    "external": {"manual-1": "外部"},
    "groups": [{"id": "group-a", "name": "入口", "members": ["a", "b"], "closed": False}],
}


def browser(root, env="personal"):
    app = web.create_app(
        root,
        None,
        root / "history.sqlite",
        8765,
        root,
        deployment=env,
        workspace_root=root,
        launcher=True,
    )
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', c.get("/").text)[1]
    return c


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "demo.yaml").write_text("Resources:\n  A:\n    Type: AWS::S3::Bucket")
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", lambda *a, **kw: pytest.fail("AWS access"))
    monkeypatch.setattr(git_source, "sync", lambda *a, **kw: pytest.fail("unexpected git access"))
    return browser(tmp_path)


def catalog(c):
    return {item["id"]: item for item in c.get(ROOT).json()["projects"]}


def action(c, tail=""):
    return ROOT + "/app" + tail + "?revision=" + catalog(c)["app"]["revision"]


def create(c, **kwargs):
    assert c.post(ROOT, json={**LOCAL, **kwargs}).is_success
    return c.get(API + "runs").json()["view_key"]


def update(key, **kw):
    return {
        "view_key": key,
        "version": 1,
        "revision": 0,
        "mode": 1,
        "repository": "web",
        "instances": False,
        "edit": EDIT,
        **kw,
    }


def test_legacy_settings_opt_in_and_dashboard(client, tmp_path):
    c = client
    key = create(c)
    assert c.get(API + "runs").json()["server_edits"]
    assert catalog(c)["app"]["summary"] == {"latest": None, "runs": 0}
    assert c.put(
        API + "preferences",
        json={
            "account": TARGET["account"],
            "region": TARGET["region"],
            "profile": "dev",
            "cache_minutes": 5,
            "additional": [{"profile": "backup"}],
        },
    ).is_success
    assert catalog(c)["app"]["aws"] == {**TARGET, "enabled": False}
    assert create(c, aws=TARGET) == key
    assert c.post(API + "runs").is_success
    c = browser(tmp_path)
    saved = c.get(API + "defaults").json()["saved"]
    assert saved["verify_on_run"] and saved["cache_minutes"] == 5
    assert saved["additional"][0]["profile"] == "backup"
    assert c.put(API + "preferences", json={**saved, "profile": "prod"}).is_success
    assert catalog(c)["app"]["aws"] == {**TARGET, "profile": "prod"}
    assert c.put(API + "preferences", json={"limit": 7}).is_success
    assert catalog(c)["app"]["aws"] == {**TARGET, "profile": "prod"}
    assert c.put(API + "preferences", json={**saved, "profile": ""}).status_code == 422
    summary = catalog(c)["app"]["summary"]
    assert summary["runs"] == 1 and summary["latest"]["count"] == 1
    assert summary["latest"]["stamp"] and summary["latest"]["partial"] is False
    assert browser(tmp_path, "company").get(ROOT).json()["projects"] == []


@pytest.mark.parametrize(
    "bad",
    [
        {"account": "0"},
        {"region": "paris"},
        {"profile": ""},
        {"profile": "AKIA" + "A" * 16},
        {"secret": "REDACT_ME"},
        {"enabled": "yes"},
    ],
)
def test_validate_before_acquisition(client, bad):
    r = client.post(
        ROOT,
        json={
            "id": "app",
            "aws": {**TARGET, **bad},
            "repositories": [
                {"id": "site", "url": "https://github.com/org/demo", "github_private": True}
            ],
        },
    )
    assert r.status_code == 422 and "REDACT_ME" not in r.text and not catalog(client)


def test_export_review_and_create_only(client):
    c = client
    create(c, aws=TARGET)
    saved = c.get(API + "defaults").json()["saved"]
    c.put(
        API + "preferences",
        json={**saved, "openai_model": "REDACT_ME", "additional": [{"profile": "REDACT_ME"}]},
    ).raise_for_status()
    result = c.get(action(c, "/export"))
    assert result.is_success and "REDACT_ME" not in result.text
    assert "location" not in result.text and "revision" not in result.text
    data = result.json()
    assert data["version"] == 1 and data["project"]["aws"] == TARGET
    assert c.post(ROOT + "/preview", json=data).json() == data
    project = data["project"]
    assert c.post(ROOT, json={**project, "create_only": True}).status_code == 409
    for bad in [
        {**data, "version": 9},
        {**data, "token": "REDACT_ME"},
        {
            **data,
            "project": {
                **project,
                "repositories": [
                    {"id": "web", "url": "https://user:REDACT_ME@github.com/org/name"}
                ],
            },
        },
    ]:
        r = c.post(ROOT + "/preview", json=bad)
        assert r.status_code == 422 and "REDACT_ME" not in r.text
    data["project"]["id"] = "copy"
    assert c.post(ROOT + "/preview", json=data).is_success
    assert list(catalog(c)) == ["app"]
    c.post(ROOT, json={**data["project"], "create_only": True}).raise_for_status()
    assert catalog(c)["copy"]["aws"] == TARGET
    assert "REDACT_ME" not in c.get("/p/copy/api/defaults").text


def test_git_lists_and_private_snapshot(client, tmp_path, monkeypatch):
    calls = []

    def revisions(url, branch, **kw):
        calls.append((url, branch, kw))
        return {"branches": ["develop"], "commits": [], "truncated": False}

    def sync(root, url, branch, commit, **kw):
        calls.append((url, branch, kw))
        folder = root / "snap"
        folder.mkdir(parents=True)
        return folder, "a" * 40

    monkeypatch.setattr(git_source, "revisions", revisions)
    monkeypatch.setattr(git_source, "sync", sync)
    c = client
    git = ROOT + "/git"
    remote = {"url": "https://github.com/org/name", "id": "web", "github_private": True}
    for invalid in [
        {**remote, "gitlab": True},
        {**remote, "path": "site"},
        {**remote, "url": "https://github.com/org/name?token=REDACT_ME"},
        {"id": "local", "path": ".."},
        {"id": "local", "path": ".aws"},
    ]:
        r = c.post(git, json=invalid)
        assert r.status_code == 422 and "REDACT_ME" not in r.text
    assert not calls
    assert c.post(git, json={**remote, "branch": ""}).json()["branches"] == ["develop"]
    assert calls[0][2]["github_private"]
    assert c.post(git, json={"id": "web", "path": "site", "branch": "main"}).is_success
    assert calls[1][2]["local"] == (tmp_path / "site").resolve()
    assert c.post(
        ROOT + "/preview", json={"version": 1, "project": {"id": "app", "repositories": [remote]}}
    ).is_success
    assert len(calls) == 2 and not catalog(c)
    create(c, repositories=[remote])
    assert calls[-1][2]["github_private"]
    c.post(action(c, "/duplicate"), json={"id": "copy"}).raise_for_status()
    assert catalog(c)["copy"]["repositories"][0]["revision"] == "a" * 40
    assert len(calls) == 3


def test_persistent_layout_revision_and_scope(client, tmp_path):
    c = client
    key = create(c)
    url = API + "edits"
    q = {"mode": 1, "repository": "web", "instances": False}
    assert c.get(url, params=q).json() == {
        "revision": 0,
        "edit": None,
        "view_key": key,
        "version": 1,
    }
    assert c.put(url, json=update(key)).json() == {"revision": 1}
    assert c.put(url, json=update(key)).status_code == 409
    assert c.put(url, json=update(key, revision=2)).status_code == 409
    for alt in ({"instances": True}, {"mode": 0}, {"repository": ""}):
        assert c.get(url, params={**q, **alt}).json()["edit"] is None
    for bad in [
        {"version": 2},
        {"mode": 11},
        {"repository": "../path"},
        {"edit": {**EDIT, "levels": {"4": {}}}},
        {"edit": {**EDIT, "hidden": ["__proto__"]}},
        {"edit": {**EDIT, "raw": "REDACT_ME"}},
    ]:
        r = c.put(url, json=update(key, revision=1, **bad))
        assert r.status_code == 422 and "REDACT_ME" not in r.text
    c = browser(tmp_path)
    assert c.get(url, params=q).json()["edit"] == EDIT
    assert c.put(url, json=update(key, revision=1)).json() == {"revision": 2}
    assert c.get("/api/edits?mode=1").status_code == 404


def test_duplicate_delete_recreate(client, tmp_path):
    c = client
    key = create(c, aws=TARGET)
    assert c.post(API + "runs").is_success
    assert c.put(API + "edits", json=update(key)).is_success
    assert c.post(action(c, "/duplicate"), json={"id": "copy"}).is_success
    assert c.post(action(c, "/duplicate"), json={"id": "copy"}).status_code == 409
    copy = "/p/copy/api/"
    assert c.get(copy + "runs").json()["runs"] == []
    assert c.get(copy + "edits?mode=1&repository=web").json()["revision"] == 0
    assert c.get(copy + "defaults").json()["saved"]["profile"] == "dev"
    delete = action(c)
    assert c.delete(delete).is_success
    assert (tmp_path / "site" / "demo.yaml").is_file()
    assert c.get(API + "runs").status_code == 404
    assert c.delete(delete).status_code == 404
    with closing(sqlite3.connect(tmp_path / "history.sqlite")) as db:
        for table in ("runs", "layouts", "annotations", "reviews"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    new = create(c)
    assert key != new
    assert c.put(API + "edits", json=update(key)).status_code == 409
    assert (
        c.put(API + "preferences", headers={"X-Archscope-View": key}, json={"limit": 2}).status_code
        == 409
    )
    c = browser(tmp_path)
    assert c.get(API + "runs").json()["view_key"] == new
    assert not c.get(API + "defaults").json()["saved"]
    assert catalog(c)["copy"]["aws"] == TARGET


def test_do_not_delete_running_job(client, monkeypatch):
    c = client
    create(c)
    started = Event()
    done = Event()

    def block(*args, **kw):
        started.set()
        done.wait(5)

    monkeypatch.setattr(web, "execute", block)
    try:
        assert c.post(API + "jobs").status_code == 202
        assert started.wait(4)
        assert c.delete(action(c)).status_code == 409
    finally:
        done.set()


def test_stale_manager_and_old_mount(client, tmp_path):
    c = client
    create(c)
    stale = browser(tmp_path)
    assert c.post(ROOT, json={**LOCAL, "create_only": False}).status_code == 422
    old = catalog(c)["app"]["revision"]
    delete = action(c)
    settings = action(c, "/export")
    duplicate = action(c, "/duplicate")
    assert c.delete(delete).is_success
    assert stale.get(API + "runs").status_code == 409
    assert c.post(ROOT, json={**LOCAL, "revision": old}).status_code == 409
    create(c)
    assert stale.post(API + "runs").status_code == 409
    assert c.delete(delete).status_code == 409
    assert c.get(settings).status_code == 409
    assert c.post(duplicate, json={"id": "copy"}).status_code == 409
    assert c.post(ROOT, json={**LOCAL, "revision": old}).status_code == 409
    revision = catalog(c)["app"]["revision"]
    assert c.post(ROOT, json={**LOCAL, "revision": revision, "aws": TARGET}).is_success
    assert c.post(ROOT, json={**LOCAL, "revision": revision}).status_code == 409
    assert catalog(c)["app"]["aws"] == TARGET


def test_preview_rejects_bad_version_and_unsafe_paths_without_fetch(client):
    for version in (True, 1.0, "1"):
        assert (
            client.post(ROOT + "/preview", json={"version": version, "project": LOCAL}).status_code
            == 422
        )
    for path in ("..", ".aws", "//host/share"):
        project = {
            "id": "sample",
            "repositories": [
                {"id": "one", "url": "https://github.com/org/demo"},
                {"id": "two", "path": path},
            ],
        }
        assert (
            client.post(ROOT + "/preview", json={"version": 1, "project": project}).status_code
            == 422
        )
        assert client.post(ROOT, json=project).status_code == 422


def test_settings_concurrency_and_profile_validation(client):
    c = client
    create(c)
    before = c.get(API + "defaults").json()["settings_revision"]
    create(c, aws=TARGET)
    assert c.put(API + "preferences?revision=" + before, json={"limit": 5}).status_code == 409
    data = c.get(API + "defaults").json()
    url = API + "preferences?revision=" + data["settings_revision"]
    updated = c.put(url, json={**data["saved"], "profile": "prod"})
    assert (
        updated.json()["settings_revision"] == c.get(API + "defaults").json()["settings_revision"]
    )
    assert c.put(url, json=data["saved"]).status_code == 409
    fake = "AKIA" + "X" * 16
    for bad in ({"additional": [{"profile": fake}]}, {"bedrock_profile": fake}):
        assert c.put(API + "preferences", json=bad).status_code == 422
    assert fake not in c.get(API + "defaults").text
    assert catalog(c)["app"]["aws"]["profile"] == "prod"


def test_protect_invalid_layout(client, tmp_path):
    c = client
    key = create(c)
    assert c.put(API + "edits", json=update(key)).is_success
    for value in ('{"version":2,"edit":{}}', "bad", '{"version":1,"edit":{}}'):
        with closing(sqlite3.connect(tmp_path / "history.sqlite")) as db, db:
            db.execute("UPDATE layouts SET content=?", (value,))
        assert c.get(API + "edits?mode=1&repository=web").status_code == 409
        assert c.put(API + "edits", json=update(key)).status_code == 409


def test_other_server_cannot_reinsert_deleted_history(client, tmp_path, monkeypatch):
    create(client)
    other = browser(tmp_path)

    def remove(*args, **kwargs):
        assert client.delete(action(client)).is_success

    monkeypatch.setattr(web, "execute", remove)
    assert other.post(API + "runs").status_code == 409
    with closing(sqlite3.connect(tmp_path / "history.sqlite")) as db:
        assert db.execute("select count(*) from runs").fetchone()[0] == 0
