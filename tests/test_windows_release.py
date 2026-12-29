"""Exercise the release gates with local files and a recording GitHub CLI."""

import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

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


def test_version_follows_highest_matching_tag_or_archive(release):
    archives = ["ArchScope-Portable-0.1.15-win-x64.zip"]
    assert release.next_version("0.1.15", {}, archives) == "0.1.16"
    tags = ["refs/tags/v0.1.9", "refs/tags/v0.1.20", "refs/tags/v0.2.99"]
    assert release.next_version("0.1.15", tags, archives) == "0.1.21"
    assert release.next_version("0.3.0", tags, archives) == "0.3.0"


@pytest.mark.parametrize("refs", [{MAIN: "b" * 64}, {MAIN: SHA, "refs/tags/v0.1.16": SHA}])
def test_superseded_or_already_published_commit_is_skipped(release, monkeypatch, refs):
    monkeypatch.setattr(release, "remote_refs", lambda: refs)
    release.publish()
    subprocess.run.assert_not_called()


def test_publish_only_matching_assets_at_tested_commit(release, tmp_path):
    package, sums = tmp_path / release.ZIP, tmp_path / release.SUMS
    package.write_bytes(b"test")
    sums.write_text("wrong", "ascii")
    with pytest.raises(ValueError, match="checksum"):
        release.publish()
    subprocess.run.assert_not_called()
    sums.write_text(f"{release.digest(package)}  {package.name}\n", "ascii")
    release.publish()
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
