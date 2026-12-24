"""Explicit GitHub/GitLab HTTPS snapshots and read-only Git revision selection."""

import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from time import sleep
from urllib.parse import urlsplit

from .input_files import (
    EXCLUDED_DIRS,
    MAX_FILE_BYTES,
    MAX_OMISSION_PATH,
    MAX_OMISSIONS,
    OMISSIONS,
    SNAPSHOT_VERSION,
    analysis_file,
)

URL = r"https://github\.com/[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_][a-zA-Z0-9._-]{0,99}"
COMMIT_ID = re.compile(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})")
BRANCH_LIMIT = 200
COMMIT_LIMIT = 50


class InvalidGitLab(ValueError):
    """Invalid project URL or disallowed GitLab instance."""


def gitlab_url(url):
    """Accept HTTPS clone paths, including a GitLab relative URL root and subgroups."""

    def split(value):
        if not re.fullmatch(
            r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?(?:/[a-zA-Z0-9_.-]+)*/?", value
        ):
            raise InvalidGitLab
        parts = urlsplit(value)
        host = parts.hostname or ""
        try:
            port = parts.port
        except ValueError as exc:
            raise InvalidGitLab from exc
        if (
            port == 0
            or host in {"github.com", "localhost"}
            or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
        ):
            raise InvalidGitLab
        path = parts.path.strip("/").split("/") if parts.path.strip("/") else []
        if any(
            not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._-]*", p) or p.endswith(".") for p in path
        ):
            raise InvalidGitLab
        return host, port or 443, path

    host, port, path = split(url)
    base = os.environ.get("ARCHSCOPE_GITLAB_URL")
    prefix = []
    if base:
        server, expected, prefix = split(base)
        if (host, port) != (server, expected) or path[: len(prefix)] != prefix:
            raise InvalidGitLab
    if len(path) < len(prefix) + 2:
        raise InvalidGitLab
    authority = host if port == 443 else f"{host}:{port}"
    return f"https://{authority}/" + "/".join(path).removesuffix(".git") + ".git"


class InvalidCommit(ValueError):
    """An abbreviated or incompatible Git object ID."""


class GitLabUnavailable(ValueError):
    """The deployment does not allow GitLab."""


class GitLabNotSelected(ValueError):
    """A company project selected GitHub for a non-GitHub URL."""


def validate_project_remote(url: str, *, company: bool, gitlab: bool, github_private: bool) -> None:
    """Check deployment policy and the selected provider without starting Git."""
    if gitlab and not company:
        raise GitLabUnavailable
    if company and not gitlab and not url.startswith("https://github.com/"):
        raise GitLabNotSelected
    validate_remote(url, gitlab, github_private)


def validate_remote(
    url: str, gitlab: bool = False, github_private: bool = False
) -> tuple[str, dict[str, bool]]:
    if gitlab:
        if github_private:
            raise ValueError
        return gitlab_url(url), {"gitlab": True}
    if not re.fullmatch(URL, url):
        raise ValueError
    return url.removesuffix(".git") + ".git", {"github_private": True} if github_private else {}


def valid_branch(branch: str) -> bool:
    return (
        re.fullmatch(r"\w[\w./-]{0,119}", branch) is not None
        and ".." not in branch
        and not branch.endswith(".")
        and all(
            part and not part.startswith(".") and not part.endswith(".lock")
            for part in branch.split("/")
        )
    )


def validate_ref(branch: str, commit: str = "", *, listing: bool = False) -> None:
    """Only a branch listing may omit the branch."""
    if (branch or not listing) and not valid_branch(branch):
        raise ValueError
    if commit and not COMMIT_ID.fullmatch(commit):
        raise InvalidCommit


def run_git(root, *args, out=None, gitlab=False, github_private=False, offline=False):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LOCALAPPDATA", "PROGRAMFILES"}
    }
    env.update(
        HOME=str(root),
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="" if offline else "https",
        GIT_CEILING_DIRECTORIES=str(root.resolve().parent),
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_LFS_SKIP_SMUDGE="1",
    )
    options = []
    if offline:
        env["GIT_OPTIONAL_LOCKS"] = "0"
        options = ["--no-pager", "-c", "core.fsmonitor=false"]
    elif gitlab or github_private:
        # Use only the installed manager for this explicit network request.
        env.update(
            {
                k: v
                for k, v in os.environ.items()
                if k.upper() in {"USERPROFILE", "APPDATA", "PROGRAMDATA", "PROGRAMFILES(X86)"}
            }
        )
        env["GCM_INTERACTIVE"] = "never"
        options = ["-c", "credential.helper=manager", "-c", "credential.interactive=false"]
        if os.name == "nt":
            options.extend(["-c", "http.sslBackend=schannel"])
    proc = subprocess.run(
        [
            "git",
            # Windows cache paths include workspace, repository and object IDs.
            "-c",
            "core.longpaths=true",
            "-c",
            "maintenance.auto=false",
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "http.followRedirects=false",
            "-c",
            "credential.helper=",
            *options,
            *args,
        ],
        cwd=root,
        env=env,
        timeout=120,
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=out or subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc.stdout.decode().strip() if out is None else ""


def _branches(work: Path, args: list[str], options: dict[str, bool]) -> dict:
    # Stream the advertisement from disk: ls-remote does not support a row limit.
    branches: list[str] = []
    truncated = False
    with tempfile.TemporaryFile() as output:
        run_git(work, *args, out=output, **options)
        output.seek(0)
        for line in output:
            if len(branches) == BRANCH_LIMIT:
                truncated = True
                break
            oid, separator, name = line.rstrip(b"\r\n").partition(b"\trefs/heads/")
            branch = name.decode("utf-8", errors="replace")
            if (
                not separator
                or not COMMIT_ID.fullmatch(oid.decode("ascii"))
                or not valid_branch(branch)
            ):
                truncated = True
                continue
            branches.append(branch)
    return {"branches": branches, "commits": [], "truncated": truncated}


def _history(work: Path, git_dir: str, branch: str) -> dict:
    # Exact ref lookup also rejects tags accepted by clone --branch. rev-list
    # reads no message, author, diff, notes or signature into the response.
    head = run_git(
        work, git_dir, "show-ref", "--verify", "--hash", "refs/heads/" + branch, offline=True
    )
    if not COMMIT_ID.fullmatch(head):
        raise ValueError
    rows = run_git(
        work,
        git_dir,
        "rev-list",
        "--timestamp",
        f"--max-count={COMMIT_LIMIT + 1}",
        head,
        "--",
        offline=True,
    ).splitlines()
    commits = []
    for row in rows[:COMMIT_LIMIT]:
        seconds, _, sha = row.partition(" ")
        if not COMMIT_ID.fullmatch(sha) or len(sha) != len(head):
            raise ValueError
        try:
            date = datetime.fromtimestamp(int(seconds), UTC)
        except (OSError, OverflowError) as exc:
            raise ValueError from exc
        commits.append({"id": sha.lower(), "date": date.isoformat()})
    return {"branches": [], "commits": commits, "truncated": len(rows) > COMMIT_LIMIT}


def _local_git_dir(local: Path) -> str:
    # Support self-contained working trees only. Do not follow gitfiles,
    # shared object stores or links to another repository's metadata.
    git = local.resolve(strict=True) / ".git"
    for relative in (
        ".",
        "config",
        "HEAD",
        "packed-refs",
        "refs",
        "refs/heads",
        "objects",
        "objects/info",
        "objects/pack",
    ):
        path = git / relative
        if path.is_symlink() or path.is_junction():
            raise ValueError
    if (
        not git.is_dir()
        or (git / "commondir").exists()
        or (git / "objects/info/alternates").exists()
    ):
        raise ValueError
    return "--git-dir=" + str(git)


def revisions(
    url: str,
    branch: str = "",
    *,
    gitlab: bool = False,
    github_private: bool = False,
    local: Path | None = None,
) -> dict:
    """List branches or the chosen branch's recent commits without touching saved snapshots."""
    validate_ref(branch, listing=True)
    with tempfile.TemporaryDirectory(prefix="archscope-") as temp:
        work = Path(temp)
        if local is not None:
            # Never run in the target or auto-discover a parent repository.
            if url or gitlab or github_private:
                raise ValueError
            git_dir = _local_git_dir(local)
            if not branch:
                return _branches(
                    work,
                    [
                        git_dir,
                        "for-each-ref",
                        "--sort=refname",
                        f"--count={BRANCH_LIMIT + 1}",
                        "--format=%(objectname)%09%(refname)",
                        "refs/heads/",
                    ],
                    {"offline": True},
                )
        else:
            url, network = validate_remote(url, gitlab, github_private)
            if not branch:
                return _branches(
                    work, ["ls-remote", "--heads", "--refs", "--sort=refname", "--", url], network
                )
            run_git(
                work,
                "clone",
                "--bare",
                "--no-tags",
                "--single-branch",
                "--branch",
                branch,
                f"--depth={COMMIT_LIMIT + 1}",
                "--filter=tree:0",
                "--",
                url,
                "history.git",
                **network,
            )
            git_dir = "--git-dir=" + str(work / "history.git")
        return _history(work, git_dir, branch)


def export(archive, base):
    total = 0
    omitted = {}
    truncated = False
    with zipfile.ZipFile(archive) as z:
        if len(z.infolist()) > 100000:
            raise ValueError
        for item in z.infolist():
            name = item.filename
            if item.is_dir():
                continue
            parts = name.split("/")
            if (
                "\\" in name
                or ":" in name
                or any(
                    not p
                    or p in {".", ".."}
                    or p.rstrip(" .") != p
                    or re.fullmatch(
                        r"(con|prn|aux|nul|com\d|lpt\d)", p.split(".")[0], re.IGNORECASE
                    )
                    for p in parts
                )
            ):
                raise ValueError
            if parts[0].lower() == OMISSIONS or any(p.lower() in EXCLUDED_DIRS for p in parts):
                continue
            if not analysis_file(Path(name)):
                continue
            link = (item.external_attr >> 16) & 0o170000 == 0o120000
            if link or item.file_size > MAX_FILE_BYTES:
                if len(omitted) < MAX_OMISSIONS and len(name) <= MAX_OMISSION_PATH:
                    omitted[name] = "link" if link else "size"
                else:
                    truncated = True
                continue
            total += item.file_size
            if total > 256 * 1024**2:
                raise ValueError
            dest = base / name
            if not dest.resolve().is_relative_to(base):
                raise ValueError
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as f:
                f.write(z.read(item))
    if omitted or truncated:
        # No link targets or file contents. A repository cannot supply the marker itself.
        with (base / OMISSIONS).open("x", encoding="utf8") as f:
            json.dump({"files": omitted, "truncated": truncated}, f)


def _rename_cache(source: Path, destination: Path) -> None:
    """Allow transient Windows file handles to close without repeating a fetch."""
    for delay in (0.025, 0.05, 0.1):
        try:
            source.rename(destination)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            sleep(delay)
    source.rename(destination)


def sync(root, url, branch, commit, *, gitlab=False, github_private=False):
    url, network = validate_remote(url, gitlab, github_private)
    validate_ref(branch, commit)
    commit = commit.lower()
    # Never reuse authenticated objects or snapshots from the anonymous path.
    key = "private:" + url if github_private else url
    cache = root / hashlib.sha256(key.encode()).hexdigest()
    cache.mkdir(exist_ok=True, parents=True)
    # Windows can reject a long cwd before Git reads core.longpaths. Git itself
    # also limits --git-dir. Keep snapshots and the persistent mirror in cache.
    if os.name == "nt" and len(str(cache.absolute()).encode("utf-16-le")) // 2 > 220:
        with tempfile.TemporaryDirectory(prefix="archscope-") as temp:
            work = Path(temp)
            if len(str(work).encode("utf-16-le")) // 2 > 220:
                raise OSError(errno.ENAMETOOLONG, "Git working directory")
            bare, local = cache / "mirror.git", work / "mirror.git"
            if bare.exists():
                shutil.copytree(bare, local, symlinks=True)
            result = _snapshot(work, cache, url, branch, commit, network)
            # Publish only a completed update, including across Windows volumes.
            with tempfile.TemporaryDirectory(dir=cache) as stage:
                updated = Path(stage) / "updated"
                previous = Path(stage) / "previous"
                shutil.move(str(local), str(updated))
                if bare.exists():
                    _rename_cache(bare, previous)
                try:
                    _rename_cache(updated, bare)
                except OSError:
                    if previous.exists():
                        _rename_cache(previous, bare)
                    raise
            return result
    return _snapshot(cache, cache, url, branch, commit, network)


def _snapshot(work, cache, url, branch, commit, network):
    bare = work / "mirror.git"
    if not bare.exists():
        with tempfile.TemporaryDirectory(dir=work) as temp:
            run_git(Path(temp), "clone", "--bare", "--no-tags", "--", url, "mirror.git", **network)
            _rename_cache(Path(temp) / "mirror.git", bare)
    else:
        run_git(bare, "fetch", "--no-tags", url, "+refs/heads/*:refs/heads/*", "--prune", **network)
    ref = "refs/heads/" + branch
    head = run_git(bare, "rev-parse", "--verify", ref + "^{commit}")
    if not COMMIT_ID.fullmatch(head):
        raise ValueError
    if commit:
        # Git can resolve a 40-digit prefix in a SHA-256 repository. Require the full ID.
        if len(commit) != len(head):
            raise InvalidCommit
        try:
            resolved = run_git(bare, "rev-parse", "--verify", commit + "^{commit}")
            if resolved != commit:
                raise InvalidCommit
            run_git(bare, "merge-base", "--is-ancestor", commit, head)
        except subprocess.CalledProcessError as exc:
            raise InvalidCommit from exc
    sha = commit or head
    # Old snapshots omit web sources. Keep their registered locations intact,
    # but re-export even the same commit on the next explicit Git update.
    dest = cache / SNAPSHOT_VERSION / sha
    if not dest.exists():
        dest.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            archive = Path(folder) / "files.zip"
            with archive.open("wb") as file:
                run_git(bare, "archive", "--format=zip", sha, out=file)
            tree = Path(folder) / "tree"
            tree.mkdir()
            export(archive, tree)
            _rename_cache(tree, dest)
    return dest, sha
