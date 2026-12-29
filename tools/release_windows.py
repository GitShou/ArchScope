"""Build in a clean Windows Actions job. Only the publish step receives GH_TOKEN."""

import argparse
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


def remote_refs():
    lines = subprocess.check_output(
        ["git", "ls-remote", "--refs", "origin", "refs/heads/main", "refs/tags/v*"],
        text=True,
    )
    return {ref: sha for sha, ref in (line.split() for line in lines.splitlines())}


def next_version(base, refs, archives):
    """Use the project version as a floor and never reuse a legacy ZIP or tag number."""
    major, minor, patch = map(int, base.split("."))
    prefix = rf"{major}\.{minor}\.(\d+)"
    for name in [*refs, *archives]:
        match = re.fullmatch(rf"refs/tags/v{prefix}", name) or re.fullmatch(
            rf"ArchScope-Portable-{prefix}-win-x64\.zip", name
        )
        if match:
            patch = max(patch, int(match[1]) + 1)
    return f"{major}.{minor}.{patch}"


def build():
    base = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    archives = [path.name for path in (ROOT / "releases/windows").glob("*.zip")]
    version = next_version(base, remote_refs(), archives)
    python = [sys.executable, "-B"]
    output = subprocess.check_output(
        [*python, "tools/build_windows.py", "--version", version, "--stable-name"], text=True
    )
    package = Path(output.splitlines()[-1])
    subprocess.run([*python, "tools/verify_windows.py", package], check=True)
    with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as env:
        print(f"WINDOWS_VERSION={version}", file=env)
        print(f"WINDOWS_DIR={package.parent}", file=env)


def publish():
    sha = os.environ["GITHUB_SHA"]
    refs = remote_refs()
    if refs["refs/heads/main"] != sha:
        print("A newer commit is on main. Skipping this build.")
        return
    if any(
        value == sha and re.fullmatch(r"refs/tags/v\d+\.\d+\.\d+", ref)
        for ref, value in refs.items()
    ):
        print("This commit already has a release tag.")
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["build", "publish"])
    if parser.parse_args().step == "build":
        build()
    else:
        publish()
