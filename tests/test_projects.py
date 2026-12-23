import re
import time
from threading import Event

import pytest
from fastapi.testclient import TestClient

from archscope.git_source import sync
from archscope.web import create_app


def ui(tmp_path):
    app = create_app(tmp_path, None, tmp_path / "history.sqlite", 8765, tmp_path)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers.update(
        {"X-Archscope": re.search('name="session" content="(.*?)"', c.get("/").text)[1]}
    )
    return c


def finish(client, key, base="/api/"):
    for _ in range(150):
        job = client.get(base + "jobs/" + key).json()
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError


def test_projects_and_jobs(tmp_path):
    for key in ("a", "b"):
        (tmp_path / key).mkdir()
        (tmp_path / key / "main.tf").write_text('resource "aws_instance" "web" {}')
    client = ui(tmp_path)
    item = {"id": "sample", "repositories": [{"id": k, "path": k} for k in ("a", "b")]}
    assert client.post("/api/projects", json=item).status_code == 200
    prefix = "/p/sample/api/"
    assert client.get(prefix + "runs", headers={"X-Archscope": "bad"}).status_code == 403

    def run():
        result = client.post(prefix + "jobs")
        assert result.status_code == 202
        job = finish(client, result.json()["job"], prefix)
        assert job["status"] == "completed", job
        return job["reused"]

    assert run() == 0
    assert run() == 2
    (tmp_path / "a/main.tf").write_text('resource "aws_instance" "changed" {}')
    assert run() == 1
    assert client.get(prefix + "runs").json()["runs"][0]["count"] == 2
    assert not client.get("/api/runs").json()["runs"]
    assert (
        client.put(
            prefix + "preferences",
            json={
                "profile": "dev",
                "ai": True,
                "instruction": "SECRET",
                "mapping": {"x": "PRIVATE"},
            },
        ).status_code
        == 200
    )
    assert not client.get("/api/defaults").json()["saved"]
    saved = ui(tmp_path).get(prefix + "defaults").json()["saved"]
    assert saved["profile"] == "dev" and "SECRET" not in str(saved) and "PRIVATE" not in str(saved)
    assert (
        client.post(
            "/api/projects", json={"id": "outside", "repositories": [{"id": "bad", "path": ".."}]}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/projects",
            json={
                "id": "nested",
                "repositories": [{"id": "a", "path": "a"}, {"id": "b", "path": "."}],
            },
        ).status_code
        == 422
    )


def test_cancel_resume(tmp_path, monkeypatch):
    from archscope import cli

    (tmp_path / "main.tf").write_text('resource "aws_instance" "web" {}')
    c = ui(tmp_path)
    entered, release = Event(), Event()
    original = cli.parse

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(cli, "parse", pause)
    key = c.post("/api/jobs").json()["job"]
    assert entered.wait(5)
    assert c.post("/api/jobs").status_code == 409
    c.post("/api/cancel")
    release.set()
    assert finish(c, key)["status"] == "cancelled"
    assert not c.get("/api/runs").json()["runs"]
    retry = c.post("/api/jobs/" + key + "/resume").json()["job"]
    assert finish(c, retry)["reused"] == 1
    assert len(c.get("/api/runs").json()["runs"]) == 1


@pytest.mark.parametrize(
    "url,branch,commit",
    [
        ("file:///local", "main", ""),
        ("https://name@github.com/a/b", "main", ""),
        ("https://github.com/a/b", "-x", ""),
        ("https://github.com/a/b", "main", "HEAD~1"),
    ],
)
def test_git_reject(tmp_path, url, branch, commit):
    with pytest.raises(ValueError):
        sync(tmp_path, url, branch, commit)


def test_file_facts(tmp_path):
    (tmp_path / "main.tf").write_text('resource "aws_instance" "web" {}')
    f = tmp_path / "app.py"
    f.write_text("requests.get('https://api.test')")
    c = ui(tmp_path)
    first = finish(c, c.post("/api/jobs").json()["job"])
    assert first["status"] == "completed"
    f.write_text("requests.get('https://other.test')")
    second = finish(c, c.post("/api/jobs").json()["job"])
    assert second["file_hits"] == 1 and second["reused"] == 0


@pytest.mark.parametrize("width", [40, 64])
def test_git_snapshots(tmp_path, monkeypatch, width):
    import subprocess
    import zipfile

    from archscope import git_source

    head = "a" * width
    previous = "b" * width
    calls = []

    def fake_git(root, *args, out=None):
        calls.append(args)
        match args[0]:
            case "clone":
                (root / "mirror.git").mkdir()
            case "fetch":
                assert root.name == "mirror.git"
            case "rev-parse":
                ref = args[-1]
                if ref == "refs/heads/main^{commit}":
                    return head
                if ref == "d" * width + "^{commit}":
                    return previous
                return ref.removesuffix("^{commit}")
            case "merge-base":
                if args[2] != previous:
                    raise subprocess.CalledProcessError(1, args)
                assert args == ("merge-base", "--is-ancestor", previous, head)
            case "archive":
                with zipfile.ZipFile(out, "w") as z:
                    z.writestr("app.py", args[-1])
            case _:
                raise AssertionError(args)

    monkeypatch.setattr(git_source, "run_git", fake_git)

    def snapshot(commit):
        return sync(tmp_path, "https://github.com/example/repo", "main", commit)

    for value in ["f" * 39, "f" * 41, "f" * 63, "f" * 65, "z" * width]:
        with pytest.raises(git_source.InvalidCommit):
            snapshot(value)
    assert not calls
    for value, expected in [("", head), (previous.upper(), previous), (previous, previous)]:
        folder, rev = snapshot(value)
        assert folder.name == rev == expected
        assert (folder / "app.py").read_text() == expected
    assert [args[0] for args in calls].count("archive") == 2
    assert [args[0] for args in calls].count("fetch") == 2
    # Wrong format, non-ancestor and an object that peels to another ID.
    for value in ["a" * (40 if width == 64 else 64), "c" * width, "d" * width]:
        with pytest.raises(git_source.InvalidCommit):
            snapshot(value)
    assert [args[0] for args in calls].count("archive") == 2


def test_web_commit_format_error(tmp_path):
    c = ui(tmp_path)
    r = c.post(
        "/api/projects",
        json={
            "id": "bad",
            "repositories": [
                {"id": "repo", "url": "https://github.com/sample/repo", "commit": "abcd"}
            ],
        },
    )
    assert r.status_code == 422
    assert "SHA-256" in r.json()["detail"]
    assert not c.get("/api/projects").json()["projects"]
