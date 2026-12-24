"""Verify the runner's checkout, including ignored files, before either GitLab job."""

import os
import re
import subprocess
from pathlib import Path


def _git(root, *args):
    # No CI token, Git hooks, file monitor, inherited GIT_DIR or index override.
    env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR") if key in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(
        [
            "git",
            "--no-optional-locks",
            "-C",
            str(root),
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.untrackedCache=false",
            "-c",
            "core.hooksPath=" + os.devnull,
            *args,
        ],
        env=env,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def verify():
    root = Path(os.environ["CI_PROJECT_DIR"]).resolve(strict=True)
    sha = os.environ["CI_COMMIT_SHA"]
    if not root.is_dir() or not (root / ".git").is_dir() or (root / ".git").is_symlink():
        return "CI_CHECKOUT_FAILED"
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha) or (
        _git(root, "rev-parse", "--verify", "HEAD").strip() != sha.encode()
    ):
        return "CI_SHA_MISMATCH"
    if _git(
        root,
        "status",
        "--porcelain=v1",
        "-z",
        "--ignored",
        "--untracked-files=all",
        "--ignore-submodules=none",
    ):
        return "CI_DIRTY_CHECKOUT"
    # Sparse checkout or assume-unchanged can hide a modification from status.
    files = _git(root, "ls-files", "-v", "-z")
    if not files or any(row and not row.startswith(b"H ") for row in files.split(b"\0")):
        return "CI_INCOMPLETE_INDEX"
    return None


def main():
    try:
        reason = verify()
    except (KeyError, OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        reason = "CI_CHECKOUT_FAILED"
    if reason:
        print(reason)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
