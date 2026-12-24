"""Verify the packaged GitLab jobs and execute their common Git guard on isolated checkouts."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from archscope import ci_checkout


@pytest.mark.parametrize(
    "name,job_name",
    [
        ("gitlab-ci.yml", "archscope-review"),
        ("gitlab-cloud.yml", "archscope-cloud"),
    ],
)
def test_jobs_reject_inherited_tokens_services_and_hooks(name, job_name):
    job = yaml.safe_load((Path(__file__).parents[1] / "tools" / name).read_text(encoding="utf8"))[
        job_name
    ]
    assert job["inherit"]["default"] is False
    assert "hooks" not in job and "services" not in job
    assert job["before_script"] == job["after_script"] == []
    if job_name == "archscope-review":
        assert "id_tokens" not in job
    else:
        assert set(job["id_tokens"]) == {"ARCHSCOPE_CI_ID_TOKEN"}


def test_static_and_cloud_use_the_same_checkout_guard():
    check = "python -I -m archscope.ci_checkout"
    for name, key, entry in (
        ("gitlab-ci.yml", "archscope-review", "archscope.ci_review"),
        ("gitlab-cloud.yml", "archscope-cloud", "archscope.ci_cloud"),
    ):
        job = yaml.safe_load(
            (Path(__file__).parents[1] / "tools" / name).read_text(encoding="utf8")
        )[key]
        script = job["script"][0]
        assert (
            script.index("set -eu")
            < script.index("cd /opt/archscope")
            < script.index(check)
            < script.index(entry)
        )
        if key == "archscope-review":
            assert script.index("--html ") < script.rindex(check) < script.index('mv "$tmp/result"')


@pytest.mark.parametrize(
    "case",
    [
        "clean",
        "wrong_sha",
        "modified",
        "staged",
        "deleted",
        "untracked",
        "ignored",
        "assume-unchanged",
        "skip-worktree",
    ],
)
def test_ci_checks_tree_before_review_or_cloud(tmp_path, case, monkeypatch, capsys):
    root = tmp_path / "fixture checkout"
    root.mkdir()
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GIT_", "CI_", "ARCHSCOPE_", "AWS_"))
    }
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", *args],
            cwd=root,
            env=env,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()

    git("init", "-q")
    (root / ".gitignore").write_bytes(b"ignored/\n")
    file = root / "PRIVATE_INPUT.yml"
    file.write_bytes(b"first\n")
    git("add", ".")
    git("commit", "-qm", "fixture")
    sha = git("rev-parse", "HEAD")
    if case == "wrong_sha":
        sha = "0" * 40
    elif case == "deleted":
        file.unlink()
    elif case == "untracked":
        (root / "PRIVATE_INPUT.ts").write_text("stale")
    elif case == "ignored":
        (root / "ignored").mkdir()
        (root / "ignored" / "PRIVATE_INPUT.tf").write_text("stale")
    elif case != "clean":
        if case in {"assume-unchanged", "skip-worktree"}:
            git("update-index", "--" + case, file.name)
        file.write_bytes(b"edited\n")
        if case == "staged":
            git("add", file.name)
    monkeypatch.setenv("CI_PROJECT_DIR", str(root))
    monkeypatch.setenv("CI_COMMIT_SHA", sha)
    monkeypatch.setenv("GIT_DIR", "wrong")
    status = ci_checkout.main()
    out, err = capsys.readouterr()
    assert "PRIVATE_INPUT" not in out + err
    if case == "clean":
        assert status == 0 and out == ""
    else:
        assert status == 2
        reason = (
            "CI_SHA_MISMATCH"
            if case == "wrong_sha"
            else "CI_INCOMPLETE_INDEX"
            if case in {"assume-unchanged", "skip-worktree"}
            else "CI_DIRTY_CHECKOUT"
        )
        assert out.strip() == reason
