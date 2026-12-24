"""Offline, per-user, side-by-side setup. The launcher and installer use only stdlib."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import BadZipFile, ZipFile

APP = "ArchScopeApp.exe"
AGENT = "ArchScopeAgent.exe"
LAUNCHER = "ArchScope.exe"
MCP = "ArchScope-MCP.exe"
STATE = "archscope-install.json"
MANIFEST = "manifest.json"
VERSION = r"[0-9][a-zA-Z0-9_.-]{0,40}"
HASH = r"[0-9a-f]{64}"


def checked(ok):
    if not ok:
        raise ValueError("invalid package or installation")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local(path: Path):
    checked(not path.is_symlink() and not path.is_junction())
    return path


def parts(name):
    """Reject unsafe ZIP names on Windows, including C: streams and DOS devices."""
    from pathlib import PureWindowsPath

    path = PureWindowsPath(name)
    checked(not path.anchor and path.parts and path.as_posix() == name and not path.is_reserved())
    for part in path.parts:
        checked(
            part not in (".", "..")
            and not part.endswith((" ", "."))
            and not re.search(r'[\x00-\x1f:<>?"|*]', part)
            and not PureWindowsPath(part).is_reserved()
        )
    return path.parts


def validate(root: Path, record: dict):
    release = record["release"]
    checked(re.fullmatch(VERSION + r"-[0-9a-f]{16}", release) and type(record["mcp"]) is bool)
    base = local(local(root / "versions") / release)
    manifest = local(base / MANIFEST)
    checked(digest(manifest) == record["manifest"])
    data = json.loads(manifest.read_bytes())
    checked(data["version"] == release.rsplit("-", 1)[0])
    expected = data["files"]
    checked(APP in expected and AGENT not in expected and MANIFEST not in expected)
    if record["mcp"]:
        expected[AGENT] = expected[APP]
    seen = set()
    for path in base.rglob("*"):
        local(path)
        if path.is_dir() or path == manifest:
            continue
        name = path.relative_to(base).as_posix()
        checked(name in expected and digest(path) == expected[name])
        seen.add(name)
    checked(seen == expected.keys())
    return base


def write_state(root, state):
    with NamedTemporaryFile("wb", dir=root, delete=False) as tmp:
        tmp.write(json.dumps(state, sort_keys=True).encode("utf-8"))
        tmp.flush()
        os.fsync(tmp.fileno())
    Path(tmp.name).replace(root / STATE)


def read_state(root):
    state = json.loads(local(root / STATE).read_bytes())
    checked(state["schema"] == 1)
    return state


@contextmanager
def maintenance(root):
    """Serialize concurrent installers. Do not keep a stale lock after a crash."""
    root.mkdir(parents=True, exist_ok=True)
    checked(local(root).is_dir())
    if not (root / STATE).is_file():
        checked(all(p.name == "setup.lock" for p in root.iterdir()))
    lock = local(root / "setup.lock")
    with lock.open("a+b") as control:
        if os.name == "nt":
            import msvcrt

            control.seek(0)
            msvcrt.locking(control.fileno(), msvcrt.LK_NBLCK, 1)
        if not (root / STATE).is_file():
            write_state(root, {"schema": 1, "current": None, "previous": None})
        yield read_state(root)


def unpack(stream, directory, mcp):
    with ZipFile(stream) as package:
        seen = set()
        for entry in package.infolist():
            name = entry.filename
            checked(name.casefold() not in seen and name.casefold() != AGENT.casefold())
            seen.add(name.casefold())
            target = directory.joinpath(*parts(name))
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
    if mcp:
        shutil.copyfile(directory / APP, directory / AGENT)


def add_launcher(executable: Path, path: Path):
    if local(path).exists():
        checked(path.is_file())
        if digest(executable) == digest(path):
            return
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp, executable.open("rb") as stream:
        shutil.copyfileobj(stream, temp)
    checked(digest(Path(temp.name)) == digest(executable))
    Path(temp.name).replace(path)


def install(root: Path, executable: Path, version: str, expected: str, mcp: bool | None):
    checked(re.fullmatch(VERSION, version) and re.fullmatch(HASH, expected))
    with (executable.parent / "payload.zip").open("rb") as stream:
        checked(hashlib.file_digest(stream, "sha256").hexdigest() == expected)
        stream.seek(0)
        with maintenance(root) as state:
            previous = state["current"]
            if mcp is None:
                mcp = bool(previous and previous["mcp"])
            component = "agent" if mcp else "manual"
            token = hashlib.sha256((expected + component).encode("ascii")).hexdigest()[:16]
            release = f"{version}-{token}"
            versions = local(root / "versions")
            versions.mkdir(exist_ok=True)
            target = local(versions / release)
            # Extraction and the final rename stay on the same filesystem.
            if not target.exists():
                with TemporaryDirectory(dir=versions) as staging:
                    directory = Path(staging) / release
                    unpack(stream, directory, mcp)
                    directory.rename(target)
            with ZipFile(stream) as package:
                manifest = hashlib.sha256(package.read(MANIFEST)).hexdigest()
            record = {"release": release, "mcp": mcp, "manifest": manifest}
            validate(root, record)
            add_launcher(executable, root / LAUNCHER)
            if mcp:
                add_launcher(executable, root / MCP)
            if previous != record:
                write_state(root, {"schema": 1, "current": record, "previous": previous})
            return release


def rollback(root):
    with maintenance(root) as state:
        checked(state["previous"])
        validate(root, state["previous"])
        state["current"], state["previous"] = state["previous"], state["current"]
        write_state(root, state)
        return state["current"]["release"]


def launch(root, args, agent):
    current = read_state(root)["current"]
    checked(current and (not agent or current["mcp"]))
    directory = validate(root, current)
    if not agent and args == ["--verify"]:
        print(current["release"], "MCP" if current["mcp"] else "manual")
        return 0
    application = directory / (AGENT if agent else APP)
    # Keep the launch directory stable across upgrades so the project catalog
    # remains in the same workspace. CLI file arguments stay caller-relative.
    working = Path.cwd() if args and args[0] == "--cli" else root
    return subprocess.run(
        [str(application), *args],
        cwd=working,
        check=False,
        env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
    ).returncode


def main(version: str, expected: str):
    exe = Path(sys.executable)
    try:
        if exe.name.casefold() in {LAUNCHER.casefold(), MCP.casefold()}:
            return launch(exe.parent, sys.argv[1:], exe.name.casefold() == MCP.casefold())
        parser = argparse.ArgumentParser(description="Install or switch the active offline build.")
        parser.add_argument(
            "--destination",
            type=Path,
            default=Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / "ArchScope",
        )
        choice = parser.add_mutually_exclusive_group()
        choice.add_argument("--with-mcp", action="store_true")
        choice.add_argument("--without-mcp", action="store_true")
        choice.add_argument("--rollback", action="store_true")
        opts = parser.parse_args()
        root = opts.destination.absolute()
        mcp = True if opts.with_mcp else False if opts.without_mcp else None
        release = rollback(root) if opts.rollback else install(root, exe, version, expected, mcp)
        print("Active build:", release)
        print("Run:", root / LAUNCHER)
        return 0
    except (OSError, ValueError, TypeError, KeyError, BadZipFile, RuntimeError) as exc:
        print("ArchScope setup or integrity check failed.", type(exc).__name__, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
