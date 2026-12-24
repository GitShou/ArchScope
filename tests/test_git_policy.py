"""Git selection and validation at the boundary between the catalog and Git."""

import subprocess
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from archscope import git_source
from archscope.projects import Catalog, Project, Source, Transfer

PUBLIC = "https://github.com/demo/sample"
BASE = "https://git.example.test:8443/team"
LAB = BASE + "/group/sample"


@pytest.fixture
def git(monkeypatch):
    monkeypatch.setenv("ARCHSCOPE_GITLAB_URL", BASE)
    command = Mock(side_effect=subprocess.SubprocessError("raw failure"))
    monkeypatch.setattr(git_source, "run_git", command)
    return command


@pytest.mark.parametrize(
    "mode, url, flags, detail",
    [
        ("personal", PUBLIC, {}, "GitのURL"),
        ("company", PUBLIC, {}, "GitのURL"),
        ("personal", PUBLIC, {"github_private": True}, "非公開GitHub"),
        ("company", PUBLIC, {"github_private": True}, "非公開GitHub"),
        ("company", LAB, {"gitlab": True}, "GitLab"),
    ],
)
def test_only_explicit_listing_and_update_reach_git(tmp_path, git, mode, url, flags, detail):
    catalog = Catalog(tmp_path / "db", tmp_path, mode)
    source = Source(id="repo", url=url, commit="A" * 40, **flags)
    project = Project(id="demo", repositories=[source])
    catalog.preview(Transfer(version=1, project=project))
    git.assert_not_called()
    assert not catalog.remote.exists()

    with pytest.raises(HTTPException, match="Gitの一覧") as listing:
        catalog.revisions(source.model_copy(update={"branch": ""}))
    with pytest.raises(HTTPException, match=detail) as update:
        catalog.update(project)
    assert listing.value.status_code == update.value.status_code == 422
    assert "raw failure" not in listing.value.detail + update.value.detail
    assert [call.args[1] for call in git.call_args_list] == ["ls-remote", "clone"]
    for call in git.call_args_list:
        assert url + ".git" in call.args
        assert {k: v for k, v in call.kwargs.items() if k != "out"} == flags


@pytest.mark.parametrize(
    "mode, options, detail",
    [
        ("personal", {"url": LAB, "gitlab": True}, "社内GitLabは会社モード"),
        ("company", {"url": LAB}, "Git の接続先"),
        ("company", {"url": LAB, "github_private": True}, "Git の接続先"),
        ("company", {"url": LAB, "gitlab": True, "github_private": True}, "GitのURL"),
        ("company", {"url": BASE + "s/group/sample", "gitlab": True}, "許可された接続先"),
        ("personal", {"url": PUBLIC, "branch": "release/.."}, "GitのURL"),
        ("personal", {"url": PUBLIC, "commit": "abcd"}, "完全なコミットID"),
        ("personal", {"path": "local", "url": PUBLIC}, "GitのURL"),
        ("personal", {"path": "local", "github_private": True}, "GitのURL"),
        ("company", {"path": "local", "commit": "a" * 40}, "GitのURL"),
    ],
)
def test_invalid_second_source_stops_before_first_fetch(tmp_path, git, mode, options, detail):
    catalog = Catalog(tmp_path / "db", tmp_path, mode)
    invalid = Source(id="other", **options)
    project = Project(id="demo", repositories=[Source(id="first", url=PUBLIC), invalid])
    with pytest.raises(HTTPException) as preview:
        catalog.preview(Transfer(version=1, project=project))
    with pytest.raises(HTTPException) as listing:
        catalog.revisions(invalid)
    with pytest.raises(HTTPException, match=detail) as update:
        catalog.update(project)
    assert preview.value.status_code == listing.value.status_code == update.value.status_code == 422
    git.assert_not_called()
    assert not catalog.remote.exists()


def test_local_history_accepts_a_branch_only_for_listing(tmp_path, git, monkeypatch):
    catalog = Catalog(tmp_path / "db", tmp_path, "personal")
    local = tmp_path / "local"
    local.mkdir()
    source = Source(id="repo", path='"local"', branch="release/v1")
    with pytest.raises(HTTPException):
        catalog.update(Project(id="demo", repositories=[source]))
    git.assert_not_called()
    git_dir = Mock(return_value="--git-dir=local")
    monkeypatch.setattr(git_source, "_local_git_dir", git_dir)
    with pytest.raises(HTTPException, match="Gitの一覧"):
        catalog.revisions(source)
    git_dir.assert_called_once_with(local)
    assert git.call_count == 1
    assert git.call_args.args[-1] == "refs/heads/release/v1"
    assert git.call_args.kwargs == {"offline": True}


def test_direct_sync_rejects_incomplete_ref_before_creating_cache(tmp_path, git):
    cache = tmp_path / "cache"
    with pytest.raises(ValueError):
        git_source.sync(cache, PUBLIC, "", "")
    with pytest.raises(git_source.InvalidCommit):
        git_source.sync(cache, PUBLIC, "main", "a" * 39)
    git.assert_not_called()
    assert not cache.exists()
