"""Exercise the release gates with local files and a recording GitHub CLI."""

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock, call

import pytest
import yaml

from archscope.portable import digest

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 64
MAIN = "refs/heads/main"


@pytest.fixture
def release(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import release_windows

    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/ArchScope")
    monkeypatch.setenv("WINDOWS_VERSION", "0.1.16")
    monkeypatch.setenv("WINDOWS_DIR", str(tmp_path))
    monkeypatch.setattr(release_windows, "remote_refs", lambda: {MAIN: SHA})
    monkeypatch.setattr(subprocess, "run", Mock())
    return release_windows


def test_workflow_requires_main_push_and_both_test_suites():
    workflow = ROOT / ".github/workflows/test.yml"
    jobs = yaml.safe_load(workflow.read_text("utf-8"))["jobs"]
    job = jobs["windows-release"]
    assert set(job["needs"]) == {"offline", "frontend"}
    assert job["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    assert job["permissions"] == {"contents": "write"}
    assert all("permissions" not in jobs[name] for name in job["needs"])
    checkout, compare, *packaging = job["steps"]
    assert checkout["uses"].startswith("actions/checkout@")
    assert compare["id"] == "inputs" and compare["run"].endswith("release_windows.py check")
    assert all(step["if"] == "steps.inputs.outputs.changed == 'true'" for step in packaging)
    assert packaging[-1]["run"].endswith("release_windows.py publish")


def test_version_follows_highest_matching_tag(release):
    tags = ["refs/tags/v0.1.9", "refs/tags/v0.1.20", "refs/tags/v0.2.99"]
    assert release.next_version("0.1.15", tags) == "0.1.21"
    assert release.next_version("0.3.0", tags) == "0.3.0"


def test_superseded_commit_is_skipped(release, monkeypatch):
    monkeypatch.setattr(release, "remote_refs", lambda: {MAIN: "b" * 64})
    cleanup = Mock()
    monkeypatch.setattr(release, "prune_releases", cleanup)
    release.publish()
    subprocess.run.assert_not_called()
    cleanup.assert_not_called()


def test_publish_only_matching_assets_at_tested_commit(release, tmp_path, monkeypatch):
    cleanup = Mock()
    monkeypatch.setattr(release, "prune_releases", cleanup)
    package, sums = tmp_path / release.ZIP, tmp_path / release.SUMS
    package.write_bytes(b"test")
    sums.write_text("wrong", "ascii")
    with pytest.raises(ValueError, match="checksum"):
        release.publish()
    subprocess.run.assert_not_called()
    sums.write_text(f"{digest(package)}  {package.name}\n", "ascii")
    subprocess.run.side_effect = subprocess.CalledProcessError(1, "gh")
    with pytest.raises(subprocess.CalledProcessError):
        release.publish()
    cleanup.assert_not_called()
    subprocess.run.side_effect = None
    release.publish()
    cleanup.assert_called_once_with("v0.1.16")
    cmd = subprocess.run.call_args.args[0]
    assert cmd[:6] == ["gh", "release", "create", "v0.1.16", str(package), str(sums)]
    assert cmd[cmd.index("--target") + 1] == SHA and "--latest" in cmd
    for path in ("README.md", "docs/13-distribution.md"):
        links = (ROOT / path).read_text("utf-8")
        for asset in (package, sums):
            assert (
                f"https://github.com/GitShou/ArchScope/releases/latest/download/{asset.name}"
                in links
            )


def test_failed_zip_verification_does_not_export_package(release, monkeypatch, tmp_path):
    env = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ENV", str(env))
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: str(tmp_path / release.ZIP))
    subprocess.run.side_effect = subprocess.CalledProcessError(1, "verify")
    with pytest.raises(subprocess.CalledProcessError):
        release.build()
    assert not env.exists()


def windows(number, **changes):
    return {
        "id": number,
        "tag_name": f"v0.1.{number}",
        "published_at": f"2026-12-{number:02}T00:00:00Z",
        "draft": False,
        "prerelease": False,
        "assets": [
            {"name": "ArchScope-Portable-win-x64.zip", "state": "uploaded"},
            {"name": "SHA256SUMS.txt", "state": "uploaded"},
        ],
        **changes,
    }


def test_input_hash_uses_tracked_content_and_paths(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import release_windows

    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()

    def snapshot():
        git("add", "-A")
        return release_windows.input_hash(git("write-tree"))

    git("init", "-q")
    source = tmp_path / "src/archscope/app.py"
    source.parent.mkdir(parents=True)
    source.write_text("original")
    original = snapshot()
    for name in (
        "README.md",
        "docs/02-spec.md",
        "tests/test_app.py",
        "frontend/tests/ui.test.mjs",
        ".github/workflows/test.yml",
        "tools/release_windows.py",
        "tools/verify_windows.py",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("ignored")
    assert snapshot() == original
    source.write_text("new")
    assert snapshot() != original
    source.write_text("original")
    assert snapshot() == original
    source.rename(source.with_name("renamed.py"))
    assert snapshot() != original
    before = snapshot()
    for name in (
        "src/archscope/services.yaml",
        "frontend/src/main.tsx",
        "frontend/src/style.css",
        "frontend/tsconfig.json",
        "frontend/cli.mjs",
        "frontend/package.json",
        "frontend/package-lock.json",
        "pyproject.toml",
        "uv.lock",
        "docs/ArchScope-Guide.html",
        "docs/windows-start.txt",
        "tools/build_windows.py",
        "tools/windows_entry.py",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("input")
        after = snapshot()
        assert after != before, name
        before = after
    path.unlink()
    assert snapshot() != before


@pytest.mark.parametrize("different", [True, False])
def test_compare_against_published_tag_not_previous_push(release, monkeypatch, different):
    latest = windows(17)
    pages = [[windows(19, draft=True), windows(18, prerelease=True), latest, windows(16)]]
    lookup = Mock(side_effect=[json.dumps(pages), json.dumps(latest)])
    monkeypatch.setattr(subprocess, "check_output", lookup)
    hashes = Mock(side_effect=["old", "new" if different else "old"])
    monkeypatch.setattr(release, "input_hash", hashes)
    assert release.needs_build() is different
    assert hashes.call_args_list == [call("FETCH_HEAD"), call(SHA)]
    assert subprocess.run.call_args.args[0][-1] == "refs/tags/v0.1.17"


def test_first_build_and_failed_lookup_are_distinct(release, monkeypatch):
    monkeypatch.setattr(subprocess, "check_output", Mock(return_value="[[]]"))
    assert release.needs_build()
    subprocess.check_output.side_effect = subprocess.CalledProcessError(1, "gh")
    with pytest.raises(subprocess.CalledProcessError):
        release.needs_build()
    subprocess.run.assert_not_called()


def test_unchanged_inputs_can_retry_failed_retention_without_rebuilding(release, monkeypatch):
    pages = [[windows(i) for i in range(14, 18)]]
    responses = [json.dumps(pages), json.dumps(windows(17))]
    monkeypatch.setattr(subprocess, "check_output", Mock(side_effect=responses))
    monkeypatch.setattr(release, "input_hash", lambda ref: "same")
    cleanup = Mock()
    monkeypatch.setattr(release, "prune_releases", cleanup)
    assert not release.needs_build()
    cleanup.assert_called_once_with("v0.1.17")


@pytest.mark.parametrize("count", [1, 2, 3, 4, 6])
def test_cleanup_keeps_latest_and_two_previous_across_pages(release, monkeypatch, count):
    # Latest can be manually selected and need not have the newest publication date.
    latest = windows(1)
    ignored = [
        windows(7, draft=True),
        windows(8, prerelease=True),
        windows(9, assets=[]),
        windows(10, tag_name="other"),
    ]
    pages = [[latest, *ignored], [windows(n) for n in range(2, count + 1)]]
    lookup = Mock(side_effect=[json.dumps(latest), json.dumps(pages)])
    monkeypatch.setattr(subprocess, "check_output", lookup)
    release.prune_releases(latest["tag_name"])
    assert "--paginate" in lookup.call_args.args[0]
    assert subprocess.run.call_args_list == [
        call(
            ["gh", "api", "--method", "DELETE", f"repos/example/ArchScope/releases/{i}"], check=True
        )
        for i in range(count - 2, 1, -1)
    ]


@pytest.mark.parametrize("latest", [windows(8), windows(5, assets=[]), windows(5, id=99)])
def test_unconfirmed_latest_never_deletes(release, monkeypatch, latest):
    pages = [[windows(n) for n in range(1, 6)]]
    lookup = Mock(side_effect=[json.dumps(latest), json.dumps(pages)])
    monkeypatch.setattr(subprocess, "check_output", lookup)
    with pytest.raises(RuntimeError, match="No releases removed"):
        release.prune_releases("v0.1.5")
    subprocess.run.assert_not_called()


def test_rerun_only_retries_cleanup(release, monkeypatch):
    monkeypatch.setattr(release, "remote_refs", lambda: {MAIN: SHA, "refs/tags/v0.1.16": SHA})
    latest = windows(16)
    pages = [[latest, windows(15), windows(14), windows(13)]]
    lookup = Mock(side_effect=[json.dumps(latest), json.dumps(pages)])
    monkeypatch.setattr(subprocess, "check_output", lookup)
    release.publish()
    subprocess.run.assert_called_once_with(
        ["gh", "api", "--method", "DELETE", "repos/example/ArchScope/releases/13"], check=True
    )
