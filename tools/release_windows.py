"""Compare committed Windows inputs before installing any packaging dependencies."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZIP = "ArchScope-Portable-win-x64.zip"
SUMS = "SHA256SUMS.txt"
KEEP_RELEASES = 3
BUILD_INPUTS = (
    "src/archscope",
    "pyproject.toml",
    "uv.lock",
    "frontend/src",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/tsconfig.json",
    "frontend/cli.mjs",
    "tools/windows_entry.py",
    "tools/build_windows.py",
    "docs/ArchScope-Guide.html",
    "docs/windows-start.txt",
)


def input_hash(revision):
    # Tree entries include the file mode, blob ID and path, independent of checkout line endings.
    entries = subprocess.check_output(
        ["git", "ls-tree", "-r", "-z", "--full-tree", revision, "--", *BUILD_INPUTS]
    )
    if not entries:
        raise RuntimeError("No Windows build inputs found")
    return hashlib.sha256(entries).hexdigest()


def remote_refs():
    lines = subprocess.check_output(
        ["git", "ls-remote", "--refs", "origin", "refs/heads/main", "refs/tags/v*"],
        text=True,
    )
    return {ref: sha for sha, ref in (line.split() for line in lines.splitlines())}


def next_version(base, refs):
    """Use the project version as a floor. Tags survive release cleanup."""
    major, minor, patch = map(int, base.split("."))
    for name in refs:
        match = re.fullmatch(rf"refs/tags/v{major}\.{minor}\.(\d+)", name)
        if match:
            patch = max(patch, int(match[1]) + 1)
    return f"{major}.{minor}.{patch}"


def build():
    import tomllib

    base = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    version = next_version(base, remote_refs())
    python = [sys.executable, "-B"]
    output = subprocess.check_output(
        [*python, "tools/build_windows.py", "--version", version, "--stable-name"], text=True
    )
    package = Path(output.splitlines()[-1])
    subprocess.run([*python, "tools/verify_windows.py", package], check=True)
    with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as env:
        print(f"WINDOWS_VERSION={version}", file=env)
        print(f"WINDOWS_DIR={package.parent}", file=env)


def is_windows_release(release):
    return (
        not release["draft"]
        and not release["prerelease"]
        and release["published_at"]
        and re.fullmatch(r"v\d+\.\d+\.\d+", release["tag_name"])
        and {ZIP, SUMS} <= {a["name"] for a in release["assets"] if a["state"] == "uploaded"}
    )


def windows_releases(path):
    pages = json.loads(
        subprocess.check_output(["gh", "api", f"{path}?per_page=100", "--paginate", "--slurp"])
    )
    return {r["id"]: r for page in pages for r in page if is_windows_release(r)}


def needs_build():
    sha = os.environ["GITHUB_SHA"]
    if remote_refs()["refs/heads/main"] != sha:
        print("Skipping superseded main commit.")
        return False
    path = f"repos/{os.environ['GITHUB_REPOSITORY']}/releases"
    releases = windows_releases(path)
    if not releases:
        print("No published Windows build yet.")
        return True
    latest = json.loads(subprocess.check_output(["gh", "api", f"{path}/latest"]))
    if latest["id"] not in releases:
        raise RuntimeError("Cannot identify the latest published Windows release")
    tag = releases[latest["id"]]["tag_name"]
    # The Actions checkout is shallow. Fetch just the tagged tree, without historical ZIPs.
    subprocess.run(
        [
            "git",
            "fetch",
            "--no-tags",
            "--depth=1",
            "--filter=blob:none",
            "origin",
            f"refs/tags/{tag}",
        ],
        check=True,
    )
    previous = input_hash("FETCH_HEAD")
    current = input_hash(sha)
    print(f"Windows inputs: {tag} {previous} / main {current}")
    if previous != current:
        return True
    print("Windows inputs unchanged. Skipping packaging and publication.")
    if len(releases) > KEEP_RELEASES:
        # A previous run may have published successfully but failed during retention.
        prune_releases(tag)
    return False


def prune_releases(tag):
    """Protect the actual latest download and keep its two immediate predecessors."""
    path = f"repos/{os.environ['GITHUB_REPOSITORY']}/releases"
    latest = json.loads(subprocess.check_output(["gh", "api", f"{path}/latest"]))
    if latest["tag_name"] != tag or not is_windows_release(latest):
        raise RuntimeError("Cannot confirm the latest Windows release. No releases removed.")
    releases = windows_releases(path)
    if latest["id"] not in releases:
        raise RuntimeError("Latest release missing from list. No releases removed.")
    del releases[latest["id"]]
    previous = sorted(releases.values(), key=lambda r: (r["published_at"], r["id"]), reverse=True)
    for old in previous[KEEP_RELEASES - 1 :]:
        print(f"Removing Windows release {old['tag_name']} (keeping the Git tag)")
        subprocess.run(["gh", "api", "--method", "DELETE", f"{path}/{old['id']}"], check=True)


def publish():
    from archscope.portable import digest

    sha = os.environ["GITHUB_SHA"]
    refs = remote_refs()
    if refs["refs/heads/main"] != sha:
        print("A newer commit is on main. Skipping this build.")
        return
    for ref, value in refs.items():
        if value == sha and re.fullmatch(r"refs/tags/v\d+\.\d+\.\d+", ref):
            print("Already tagged. Retrying release cleanup only.")
            prune_releases(ref.removeprefix("refs/tags/"))
            return
    folder = Path(os.environ["WINDOWS_DIR"])
    package, sums = folder / ZIP, folder / SUMS
    if sums.read_text("ascii") != f"{digest(package)}  {ZIP}\n":
        raise ValueError("Windows ZIP checksum mismatch")
    tag = "v" + os.environ["WINDOWS_VERSION"]
    subprocess.run(
        [
            "gh",
            "release",
            "create",
            tag,
            str(package),
            str(sums),
            "--repo",
            os.environ["GITHUB_REPOSITORY"],
            "--target",
            sha,
            "--latest",
            "--title",
            f"ArchScope {tag} (Windows x64)",
            "--notes",
            f"Windows x64 ポータブル版。{ZIP} をすべて展開し、ArchScope.exe を起動してください。\n\nCommit: {sha}",
        ],
        check=True,
    )
    prune_releases(tag)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["check", "build", "publish"])
    step = parser.parse_args().step
    if step == "check":
        changed = needs_build()
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            print(f"changed={str(changed).lower()}", file=output)
    elif step == "build":
        build()
    else:
        publish()
