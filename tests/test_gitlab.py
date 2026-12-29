"""Offline company GitLab tests. Only the clone/fetch transport is substituted."""

import os
import re
import subprocess
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import git_source
from archscope.web import create_app

SERVER = "https://gitlab.example.test:8443/gitlab"
URL = SERVER + "/division/team/infra"


@pytest.mark.parametrize(
    "bad",
    [
        "http://gitlab.example.test/team/repo",
        "git@gitlab.example.test:team/repo.git",
        "https://user:token@gitlab.example.test/team/repo",
        URL + "?private_token=secret",
        URL + "#foo",
        URL + "/../other",
        URL + "/-/tree/main",
        SERVER + "/team/%2e%2e/project",
        "https://github.com/user/project",
        "https://gitlab.example.test:99999/team/repo",
    ],
)
def test_invalid_url(bad, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_GITLAB_URL", raising=False)
    with pytest.raises(git_source.InvalidGitLab):
        git_source.gitlab_url(bad)


def test_instance_boundary(monkeypatch):
    monkeypatch.setenv("ARCHSCOPE_GITLAB_URL", SERVER + "/")
    assert git_source.gitlab_url(URL + ".git/") == URL + ".git"
    for other in (
        URL.replace(":8443", ""),
        URL.replace(".test", ".test.attacker"),
        URL.replace("/gitlab/", "/gitlab2/"),
        SERVER + "/repo",
    ):
        with pytest.raises(git_source.InvalidGitLab):
            git_source.gitlab_url(other)


def test_credential_isolation(tmp_path, monkeypatch):
    calls = []

    def capture(args, **kwargs):
        calls.append((args, kwargs["env"]))
        return subprocess.CompletedProcess(args, 0, stdout=b"")

    monkeypatch.setenv("GIT_SSL_NO_VERIFY", "1")
    monkeypatch.setattr(subprocess, "run", capture)
    git_source.run_git(tmp_path, "fetch", URL, gitlab=True)
    git_source.run_git(tmp_path, "fetch", "https://github.com/test/test")
    (cmd, env), (public, _) = calls
    assert "credential.helper=manager" in cmd and "credential.helper=manager" not in public
    assert env["GCM_INTERACTIVE"] == "never" and env["GIT_ALLOW_PROTOCOL"] == "https"
    assert "GIT_SSL_NO_VERIFY" not in env and "http.followRedirects=false" in cmd
    if os.name == "nt":
        assert "http.sslBackend=schannel" in cmd


def client(base, mode):
    app = create_app(base, None, base / "db.sqlite", 8765, base, deployment=mode, launcher=True)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', c.get("/").text)[1]
    return c


def test_legacy_project_form(tmp_path, monkeypatch):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)

    def unexpected(*args, **kwargs):
        pytest.fail("no credential lookup or connection for an unselected provider")

    monkeypatch.setattr(git_source, "sync", unexpected)
    c = client(tmp_path, "company")
    repo = {"id": "main", "url": URL, "branch": "main", "path": "", "commit": ""}
    data = {"id": "sample", "repositories": [repo]}
    response = c.post("/api/projects", json=data)
    assert response.status_code == 422 and "Git の接続先" in response.json()["detail"]
    data["id"] = "123"
    response = c.post("/api/projects", json=data)
    assert response.status_code == 422 and "プロジェクトID" in response.json()["detail"]
    data["id"] = "valid"
    repo["id"] = "123"
    assert "リポジトリID" in c.post("/api/projects", json=data).json()["detail"]


def test_long_cache_retries_only_a_transient_windows_rename_error(tmp_path, monkeypatch):
    original = type(tmp_path).rename
    attempts = []
    source = tmp_path / "updated"
    target = tmp_path / "mirror.git"
    source.mkdir()
    (source / "marker").write_text("ready")

    def rename(path, destination):
        attempts.append(path)
        if len(attempts) == 1:
            error = PermissionError("sharing violation")
            error.winerror = 32
            raise error
        return original(path, destination)

    monkeypatch.setattr(type(tmp_path), "rename", rename)
    git_source._rename_cache(source, target)
    assert attempts == [source, source] and (target / "marker").read_text() == "ready"
    with pytest.raises(FileNotFoundError):
        git_source._rename_cache(source, target)
    assert len(attempts) == 3


@pytest.mark.parametrize("long_path", [False, True])
def test_company_import(tmp_path, monkeypatch, long_path, synthetic_git_remote):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setenv("ARCHSCOPE_GITLAB_URL", SERVER)
    origin = tmp_path / "fixture"
    origin.mkdir()
    workspace = tmp_path
    if long_path:
        workspace = tmp_path / ("long-workspace-" * 7)
        workspace.mkdir()

    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.test",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=" + os.devnull,
                *args,
            ],
            cwd=origin,
            text=True,
        ).strip()

    git("init", "-b", "release/v1")
    source = origin / "main.tf"
    source.write_text('resource "aws_instance" "web" {}')
    git("add", ".")
    git("commit", "-m", "one")
    first = git("rev-parse", "HEAD")
    original = subprocess.run
    calls = []
    fail_fetch = False

    def transport(args, **kwargs):
        if "clone" in args or "fetch" in args:
            assert "credential.helper=manager" in args and URL + ".git" in args
            if os.name == "nt":
                assert len(str(kwargs["cwd"])) < 260
            calls.append("clone" if "clone" in args else "fetch")
            if fail_fetch:
                raise subprocess.CalledProcessError(128, ["git", "fetch"], stderr=b"SECRET")
            remote = synthetic_git_remote(origin, original, kwargs["env"])
            args = [remote if arg == URL + ".git" else arg for arg in args]
            kwargs["env"] = {**kwargs["env"], "GIT_ALLOW_PROTOCOL": "file"}
        assert not any(str(arg).startswith("https://") for arg in args)
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", transport)
    repo = {"id": "main", "url": URL, "branch": "release/v1", "gitlab": True}
    data = {"id": "team", "repositories": [repo]}
    api = "/api/projects"
    assert client(workspace, "personal").post(api, json=data).status_code == 422
    c = client(workspace, "company")
    assert c.get(api).json()["gitlab"]
    assert not calls

    def save(expected):
        res = c.post(api, json=data)
        assert res.is_success, res.json()
        saved = c.get(api).json()["projects"][0]["repositories"][0]
        assert saved["gitlab"] and saved["revision"] == expected
        assert "location" not in saved

    save(first)
    source.write_text('resource "aws_instance" "other" {}')
    git("commit", "-am", "two")
    save(git("rev-parse", "HEAD"))
    repo["commit"] = first
    save(first)
    assert calls == ["clone", "fetch", "fetch"]
    cached = next((workspace / "sources").rglob(first + "/main.tf"))
    assert cached.read_text().endswith('"web" {}')
    if long_path:
        assert len(str(cached)) > 300
        fail_fetch = True
        failed = c.post(api, json=data)
        assert failed.status_code == 422 and "VPN" in failed.text and "SECRET" not in failed.text
        fail_fetch = False
        save(first)
        assert calls[-2:] == ["fetch", "fetch"]
    repo["url"] = URL + "?token=SECRET"
    bad = c.post(api, json=data)
    assert bad.status_code == 422 and "SECRET" not in bad.text
    assert "SECRET" not in c.get(api).text


@pytest.mark.parametrize("code,label", [(206, "パスが長"), (267, "作業フォルダー")])
def test_local_git_path_error_is_not_a_network_error(tmp_path, monkeypatch, code, label):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    error = OSError("SECRET")
    error.winerror = code
    monkeypatch.setattr(git_source, "sync", Mock(side_effect=error))
    repo = {"id": "main", "url": URL, "gitlab": True}
    response = client(tmp_path, "company").post(
        "/api/projects", json={"id": "team", "repositories": [repo]}
    )
    assert response.status_code == 422
    assert label in response.json()["detail"]
    assert "VPN" not in response.text and "SECRET" not in response.text
