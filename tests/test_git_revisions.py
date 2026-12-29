"""Only synthetic Git objects are used. No request to GitHub, GitLab or a credential store."""

import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from archscope import git_source

PUBLIC = "https://github.com/demo/infra"
COMPANY = "https://git.example.test/team/infra"


@pytest.fixture
def origin(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return git_source.run_git(
            repo,
            "-c",
            "user.name=Testing",
            "-c",
            "user.email=example@example.test",
            *args,
        )

    git("init", "-b", "main")
    source = repo / "app.py"
    source.write_text("# one")
    git("add", "app.py")
    git("commit", "-m", "PRIVATE message")
    first = git("rev-parse", "HEAD")
    git("branch", "release/v1")
    git("tag", "v1")
    source.write_text("# two")
    git("commit", "-am", "PRIVATE second")
    head = git("rev-parse", "HEAD")
    source.write_text("# uncommitted")
    return repo, first, head


@pytest.fixture
def network(origin, monkeypatch, synthetic_git_remote):
    repo, _, _ = origin
    original = subprocess.run
    calls = []
    monkeypatch.delenv("ARCHSCOPE_GITLAB_URL", raising=False)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GITHUB_TOKEN", "SECRET")
    monkeypatch.setenv("GIT_ASKPASS", "SECRET")

    def transport(args, **kwargs):
        env = kwargs["env"]
        assert env["GIT_TERMINAL_PROMPT"] == "0" and "SECRET" not in str(env)
        assert "GIT_CONFIG_COUNT" not in env
        assert "http.followRedirects=false" in args
        urls = [arg for arg in args if str(arg).startswith("https://")]
        if urls:
            assert urls in [[PUBLIC + ".git"], [COMPANY + ".git"]]
            assert env["GIT_ALLOW_PROTOCOL"] == "https"
            manager = "credential.helper=manager" in args
            if manager:
                assert env["GCM_INTERACTIVE"] == "never"
                assert "credential.interactive=false" in args
                if os.name == "nt":
                    assert "http.sslBackend=schannel" in args
            command = next(cmd for cmd in ("ls-remote", "clone", "fetch") if cmd in args)
            calls.append((command, manager))
            remote = synthetic_git_remote(repo, original, env, as_uri=True)
            args = [remote if arg in urls else arg for arg in args]
        else:
            assert "credential.helper=manager" not in args
        kwargs["env"] = {**env, "GIT_ALLOW_PROTOCOL": "file"}
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", transport)
    return calls


def assert_history(rows, *commits):
    assert rows["branches"] == []
    assert [c["id"] for c in rows["commits"]] == list(commits)
    for entry in rows["commits"]:
        assert set(entry) == {"id", "date"}
        assert datetime.fromisoformat(entry["date"]).tzinfo is not None
    assert "PRIVATE" not in str(rows)


@pytest.mark.parametrize(
    "url, options",
    [(PUBLIC, {}), (PUBLIC, {"github_private": True}), (COMPANY, {"gitlab": True})],
)
def test_remote_refs(origin, network, url, options):
    _, first, head = origin
    assert git_source.revisions(url, **options) == {
        "branches": ["main", "release/v1"],
        "commits": [],
        "truncated": False,
    }
    rows = git_source.revisions(url, "main", **options)
    assert_history(rows, head, first)
    assert not rows["truncated"]
    assert network == [("ls-remote", bool(options)), ("clone", bool(options))]
    assert_history(git_source.revisions(url, "release/v1", **options), first)
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        git_source.revisions(url, "v1", **options)  # A tag alone is not a branch.


def test_private_snapshot_isolated_and_pinned(tmp_path, origin, network):
    _, first, head = origin
    cache = tmp_path / "cache"
    path, sha = git_source.sync(cache, PUBLIC, "main", first.upper(), github_private=True)
    assert sha == first and (path / "app.py").read_text() == "# one"
    with pytest.raises(git_source.InvalidCommit):
        git_source.sync(cache, PUBLIC, "release/v1", head, github_private=True)
    public, _ = git_source.sync(cache, PUBLIC, "main", first)
    assert public.parent != path.parent
    assert network == [("clone", True), ("fetch", True), ("clone", False)]


@pytest.mark.parametrize(
    "url, branch, options",
    [
        ("https://user:token@github.com/demo/infra", "", {"github_private": True}),
        ("https://github.com.example.test/demo/infra", "", {"github_private": True}),
        (PUBLIC + "?token=SECRET", "main", {"github_private": True}),
        (PUBLIC, "main", {"github_private": True, "gitlab": True}),
        (COMPANY, "", {"github_private": True}),
        (PUBLIC, "refs/../main", {}),
        (PUBLIC, "--help", {}),
        (PUBLIC, "main@{1}", {}),
        (PUBLIC, "main//other", {}),
        (PUBLIC, "main.lock", {}),
    ],
)
def test_reject_before_invoking_git(monkeypatch, tmp_path, url, branch, options):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("must not start Git"))
    with pytest.raises(ValueError):
        git_source.revisions(url, branch, **options)
    with pytest.raises(ValueError):
        git_source.sync(tmp_path, url, branch or "main", "", **options)


def test_local_read_only_and_limited(origin, monkeypatch):
    repo, first, head = origin
    original = subprocess.run

    def offline(args, **kwargs):
        env = kwargs["env"]
        assert not env["GIT_ALLOW_PROTOCOL"] and env["GIT_NO_LAZY_FETCH"] == "1"
        assert "credential.helper=manager" not in args and "core.fsmonitor=false" in args
        assert not Path(kwargs["cwd"]).is_relative_to(repo)
        assert not any(a in args for a in ("checkout", "fetch", "clone", "pull"))
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", offline)
    assert git_source.revisions("", local=repo)["branches"] == ["main", "release/v1"]
    assert_history(git_source.revisions("", "main", local=repo), head, first)
    monkeypatch.setattr(git_source, "BRANCH_LIMIT", 1)
    monkeypatch.setattr(git_source, "COMMIT_LIMIT", 1)
    assert git_source.revisions("", local=repo) == {
        "branches": ["main"],
        "commits": [],
        "truncated": True,
    }
    rows = git_source.revisions("", "main", local=repo)
    assert_history(rows, head)
    assert rows["truncated"]
    assert (repo / "app.py").read_text() == "# uncommitted"


def test_local_excludes_parent_git_and_redirected_worktree(origin, monkeypatch):
    repo, *_ = origin
    child = repo / "sub"
    child.mkdir()
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("must not start Git"))
    for options in ({"github_private": True}, {"gitlab": True}):
        with pytest.raises(ValueError):
            git_source.revisions("", local=repo, **options)
    with pytest.raises(ValueError):
        git_source.revisions(PUBLIC, local=repo)
    with pytest.raises(ValueError):
        git_source.revisions("", local=child)
    (child / ".git").write_text("gitdir: ../.git")
    with pytest.raises(ValueError):
        git_source.revisions("", local=child)
    (repo / ".git/objects/info/alternates").write_text("../other/objects")
    with pytest.raises(ValueError):
        git_source.revisions("", "main", local=repo)


def test_local_packed_branches_and_unicode(origin):
    repo, first, head = origin
    git_source.run_git(repo, "branch", "作業/一")
    git_source.run_git(repo, "pack-refs", "--all")
    assert "作業/一" in git_source.revisions("", local=repo)["branches"]
    assert_history(git_source.revisions("", "作業/一", local=repo), head, first)
