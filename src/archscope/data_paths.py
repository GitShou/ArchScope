"""Application-owned data. Do not redirect the user's profile or external tools."""

import os
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

_portable: Path | None = None


def configure_portable(directory: Path) -> None:
    """Called once by the Windows entry point, before starting any workers."""
    global _portable
    if not directory.is_absolute() or directory.resolve() != directory:
        raise OSError("Invalid portable data directory")
    paths = [directory, directory / "sources"]
    for name in ("history.sqlite", "assist.sqlite"):
        paths.extend(directory / (name + suffix) for suffix in ("", "-wal", "-shm", "-journal"))
    if any(p.is_symlink() or p.is_junction() for p in paths):
        raise OSError("Links are not supported in portable storage")
    _portable = directory


def data_dir() -> Path:
    return _portable or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ArchScope"


def launcher_root() -> Path:
    return _portable.parent if _portable else Path.cwd()


def overlaps_package(path: Path) -> bool:
    """Do not scan the running application or another project's cached inputs."""
    if _portable is None:
        return False
    app = _portable.parent
    return app.is_relative_to(path) or any(
        path.is_relative_to(folder) for folder in (_portable, app / "_internal", app / "notices")
    )


def workspace_identity(db: Path, base: Path, *, allow_external: bool) -> Path | str:
    """Only the default portable picker follows its DB when the folder moves."""
    if (
        not _portable
        or not allow_external
        or base != _portable.parent
        or db.resolve() != _portable / "history.sqlite"
    ):
        return base

    # Separate portable copies created from a clean ZIP must not reuse browser
    # edits for a similarly named project served on the same loopback port.
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='portable_workspace'"
        ).fetchone():
            conn.execute("CREATE TABLE portable_workspace(version INTEGER PRIMARY KEY, uid TEXT)")
            conn.execute("INSERT INTO portable_workspace VALUES (1, ?)", (secrets.token_hex(16),))
        rows = conn.execute("SELECT version,uid FROM portable_workspace LIMIT 2").fetchall()
        if len(rows) != 1 or rows[0][0] != 1 or not re.fullmatch(r"[0-9a-f]{32}", str(rows[0][1])):
            raise ValueError("Invalid portable workspace")
        return "portable:" + rows[0][1]
