"""Build in a clean Windows Actions job. Only the publish step receives GH_TOKEN."""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from archscope.portable import digest

ROOT = Path(__file__).resolve().parents[1]
ZIP = "ArchScope-Portable-win-x64.zip"
SUMS = "SHA256SUMS.txt"
KEEP_RELEASES = 3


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


def prune_releases(tag):
    """Protect the actual latest download and keep its two immediate predecessors."""
    path = f"repos/{os.environ['GITHUB_REPOSITORY']}/releases"
    latest = json.loads(subprocess.check_output(["gh", "api", f"{path}/latest"]))
    if latest["tag_name"] != tag or not is_windows_release(latest):
        raise RuntimeError("Cannot confirm the latest Windows release. No releases removed.")
    pages = json.loads(
        subprocess.check_output(["gh", "api", f"{path}?per_page=100", "--paginate", "--slurp"])
    )
    releases = {r["id"]: r for page in pages for r in page if is_windows_release(r)}
    if latest["id"] not in releases:
        raise RuntimeError("Latest release missing from list. No releases removed.")
    del releases[latest["id"]]
    previous = sorted(releases.values(), key=lambda r: (r["published_at"], r["id"]), reverse=True)
    for old in previous[KEEP_RELEASES - 1 :]:
        print(f"Removing Windows release {old['tag_name']} (keeping the Git tag)")
        subprocess.run(["gh", "api", "--method", "DELETE", f"{path}/{old['id']}"], check=True)


def publish():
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
    parser.add_argument("step", choices=["build", "publish"])
    if parser.parse_args().step == "build":
        build()
    else:
        publish()
