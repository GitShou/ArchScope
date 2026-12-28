import re
import sys

import pytest
from fastapi.testclient import TestClient

from archscope import projects, web


def launch(tmp_path, monkeypatch, *args):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(web, "__file__", str(tmp_path / "web.py"))
    dist = tmp_path / "static"
    dist.mkdir(exist_ok=True)
    for name in ("app.js", "app.css"):
        (dist / name).touch()
    monkeypatch.setattr(sys, "argv", ["archscope-web", "--db", "test.sqlite", *args])
    apps = []
    monkeypatch.setattr(web.uvicorn.Server, "run", lambda server: apps.append(server.config.app))
    web.main()
    client = TestClient(apps[0], base_url="http://127.0.0.1:8765")
    home = client.get("/").text
    assert 'data-launcher="1"' in home
    client.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', home)[1]
    return client


def test_launcher(tmp_path, monkeypatch):
    folder = tmp_path / "orders"
    folder.mkdir()
    (folder / "main.tf").write_text('resource "aws_instance" "web" {}')
    client = launch(tmp_path, monkeypatch)
    assert client.get("/api/projects").json()["projects"] == []
    assert client.post("/api/jobs").status_code == 404
    assert client.get("/api/runs").status_code == 404
    item = {"id": "orders", "repositories": [{"id": "main", "path": "orders"}]}
    assert client.post("/api/projects", json=item).is_success
    for c in (client, launch(tmp_path, monkeypatch)):
        assert c.get("/api/projects").json()["projects"][0]["id"] == "orders"
        assert 'data-launcher="0"' in c.get("/p/orders/").text
        assert c.get("/p/orders/api/runs").json()["repo"] == "orders"
    with pytest.raises(SystemExit):
        launch(tmp_path, monkeypatch, "--config", "missing.yaml")


def test_absolute_paths(tmp_path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    repo = tmp_path / "日本語 repo"
    repo.mkdir()
    (repo / "main.tf").write_text('resource "aws_instance" "web" {}')
    client = launch(app, monkeypatch)
    source = {"id": "repo", "path": f'"{repo}"'}
    item = {"id": "test", "repositories": [source]}
    api = "/api/projects"
    assert client.post(api, json=item).is_success
    saved = client.get(api).json()["projects"][0]["repositories"][0]
    assert saved["path"] == str(repo)
    for invalid in [repo.parent / "missing", repo / "main.tf", repo.anchor, '""', "../app"]:
        source["path"] = str(invalid)
        assert client.post(api, json=item).status_code == 422
    restricted = launch(app, monkeypatch, "--workspace", str(app))
    source["path"] = str(repo)
    assert restricted.post(api, json=item).status_code == 422
    source["path"] = str(app / "static")
    assert restricted.post(api, json=item).is_success
    item["repositories"].append({"id": "dup", "path": "static"})
    assert restricted.post(api, json=item).status_code == 422


def test_folder_scope(tmp_path, monkeypatch):
    root = tmp_path / "app"
    root.mkdir()
    outside = tmp_path / "別の repo"
    outside.mkdir()
    db = tmp_path / "catalog.sqlite"
    catalog = projects.Catalog(db, root, "company", allow_external=True)
    item = projects.Project(id="test", repositories=[projects.Source(id="main", path=str(outside))])
    assert catalog.save(item)
    monkeypatch.setattr(projects, "choose_folder", lambda cancel: "")
    assert catalog.pick() == {"path": ""}
    monkeypatch.setattr(projects, "choose_folder", lambda cancel: str(outside))
    assert catalog.pick()["path"] == str(outside)
    assert not catalog.save(item)
    restored = projects.Catalog(db, root, "company", allow_external=True)
    assert restored.resolve(restored.rows()["test"]) == {"main": outside}
    assert not restored.save(item)
    restricted = projects.Catalog(db, root, "company")
    assert not restricted.rows()
    with pytest.raises(web.HTTPException):
        restricted.pick()
    with pytest.raises(web.HTTPException):
        restricted.save(item)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows folder picker")
def test_folder_api(tmp_path, monkeypatch):
    client = launch(tmp_path, monkeypatch)
    monkeypatch.setattr(projects, "choose_folder", lambda cancel: str(tmp_path))
    url = "/api/projects/folder"
    assert client.post(url, headers={"X-Archscope": "bad"}).status_code == 403
    assert client.post(url).json() == {"path": "."}


def test_folder_picker_does_not_lock_saving_or_return_stale_path(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    root = tmp_path / "app"
    root.mkdir()
    (root / "repo").mkdir()
    catalog = projects.Catalog(tmp_path / "db", root, "unified")
    cancel, opened = Event(), Event()

    def pending(stop):
        opened.set()
        assert stop.wait(5)
        return str(root / "repo")

    monkeypatch.setattr(projects, "choose_folder", pending)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(catalog.pick, cancel)
        try:
            assert opened.wait(5)
            with pytest.raises(web.HTTPException) as busy:
                catalog.pick()
            assert busy.value.status_code == 409
            item = projects.Project(
                id="test", repositories=[projects.Source(id="main", path="repo")]
            )
            assert catalog.save(item)
        finally:
            cancel.set()
        assert result.result(timeout=5) == {"path": ""}
    monkeypatch.setattr(projects, "choose_folder", lambda stop: str(root / "repo"))
    assert catalog.pick() == {"path": "repo"}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows folder picker")
def test_refresh_cancels_picker_and_allows_retry(tmp_path, monkeypatch):
    client = launch(tmp_path, monkeypatch)
    url = "/api/projects/folder"

    def pending(cancel):
        assert cancel.wait(5)
        return ""

    async def disconnected():
        return {"type": "http.disconnect"}

    with monkeypatch.context() as patch:
        patch.setattr(projects, "choose_folder", pending)
        patch.setattr(web.Request, "receive", property(lambda request: disconnected))
        assert client.post(url).json() == {"path": ""}
    monkeypatch.setattr(projects, "choose_folder", lambda stop: str(tmp_path))
    assert client.post(url).json() == {"path": "."}
