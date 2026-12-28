"""Check an extracted ArchScope release without traversing user data."""

import hashlib
import json
import re
from pathlib import Path

APP = "ArchScope.exe"
MANIFEST = "manifest.json"
VERSION = r"[0-9][a-zA-Z0-9._-]{0,40}"
REQUIRED = {
    APP,
    "_internal/archscope/static/app.js",
    "_internal/archscope/static/app.css",
    "_internal/archscope/static/ArchScope-Guide.html",
}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check(ok: bool) -> None:
    if not ok:
        raise ValueError("Invalid portable package. Extract the original ZIP into a new folder.")


def verify(root: Path) -> str:
    """Match files from disk to the manifest. Never open a path supplied by JSON."""
    manifest = root / MANIFEST
    _check(not manifest.is_symlink() and manifest.is_file())
    info = json.loads(manifest.read_bytes())
    _check(isinstance(info, dict))
    version, expected = info.get("version"), info.get("files")
    _check(isinstance(version, str) and re.fullmatch(VERSION, version) is not None)
    _check(isinstance(expected, dict) and REQUIRED.issubset(expected))
    # Ignore projects, data and user files beside the EXE. Check every file inside
    # the shipped runtime, including unexpected modules left by an in-place update.
    pending = [root / APP, root / "_internal", root / "notices", root / "はじめに.txt"]
    seen: set[str] = set()
    while pending:
        entry = pending.pop()
        _check(not entry.is_symlink() and not entry.is_junction())
        if entry.is_dir():
            pending.extend(entry.iterdir())
            continue
        name = entry.relative_to(root).as_posix()
        _check(name in expected and entry.is_file() and digest(entry) == expected[name])
        seen.add(name)
    _check(seen == expected.keys())
    return version
