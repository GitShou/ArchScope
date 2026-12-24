"""Reference legacy project storage in place. Never fetch repositories during migration."""

import json
import re
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import project_scope

_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,59}")


@dataclass(frozen=True)
class Storage:
    workspace: str
    name: str
    cache: str
    ledger: str | None = None

    def scope(self, c: sqlite3.Connection) -> str:
        row = c.execute(
            "SELECT generation FROM project_epochs WHERE workspace=? AND name=?",
            (self.workspace, self.name),
        ).fetchone()
        # A stored NULL historically had a suffix; a missing row did not.
        return project_scope.registered(self.workspace, self.name, str(row[0]) if row else None)

    @property
    def budget(self) -> str:
        return self.ledger or project_scope.registered_budget(self.workspace, self.name)


def backup(db: Path) -> str:
    """Publish only a complete, consistent SQLite copy (including committed WAL pages)."""
    with tempfile.NamedTemporaryFile(
        dir=db.parent, prefix=db.name + ".pre-unified-", suffix=".tmp", delete=False
    ) as f:
        path = Path(f.name)
    try:
        with closing(sqlite3.connect(db)) as source, closing(sqlite3.connect(path)) as dest:
            source.backup(dest)
            if dest.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("移行前のバックアップを確認できません")
        return path.rename(path.with_suffix(".bak")).name
    finally:
        path.unlink(missing_ok=True)


def _table(c, name):
    return c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()


def reserved(c, storage: Storage) -> bool:
    """A former legacy ID may now fund a new unified registration."""
    return bool(
        _table(c, "project_refs")
        and c.execute(
            "SELECT 1 FROM project_refs WHERE ledger=? AND origin<>?",
            (storage.budget, storage.workspace),
        ).fetchone()
    )


def _alias(name: str, env: str, taken: set[str], reserved: set[str]) -> str:
    if name not in taken:
        return name
    index = 1
    while True:
        suffix = "-" + env + (f"-{index}" if index > 1 else "")
        alias = name[: 60 - len(suffix)] + suffix
        if alias not in taken and alias not in reserved:
            return alias
        index += 1


def initialize(db: Path, workspace: str, origins: dict[str, str]) -> None:
    """Add bindings atomically. Existing assignments survive later imports and deletions."""
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        mapped = {}
        ledgers = set()
        if _table(c, "project_refs"):
            for name, origin, slot, cache, ledger in c.execute(
                "SELECT name,origin,slot,cache,ledger FROM project_refs WHERE workspace=?",
                (workspace,),
            ):
                if any(k != workspace and k not in origins for k in (origin, cache)):
                    raise ValueError("移行元のワークスペースを確認してください")
                if ledger in ledgers:
                    raise ValueError("移行元の月額台帳に重複があります")
                mapped[origin, slot] = name
                ledgers.add(ledger)
        taken = set(mapped.values())
        pending = []
        for origin, env in origins.items():
            # Include deleted registrations. Their monthly ledger still applies on reuse.
            for slot, raw in c.execute(
                "SELECT name,content FROM projects WHERE workspace=? "
                "UNION SELECT name,NULL FROM project_epochs e WHERE workspace=? AND NOT EXISTS "
                "(SELECT 1 FROM projects p WHERE p.workspace=e.workspace AND p.name=e.name) "
                "ORDER BY name",
                (origin, origin),
            ):
                if (origin, slot) in mapped:
                    continue
                if project_scope.registered_budget(origin, slot) in ledgers:
                    if raw is not None:
                        raise ValueError(
                            "統合後に旧登録が再作成されています。月額台帳の対応を確認してください"
                        )
                    continue
                if not _NAME.fullmatch(slot):
                    raise ValueError("移行元のプロジェクトIDを確認してください")
                if raw is not None:
                    data = json.loads(raw)
                    if (
                        not isinstance(data, list)
                        or not data
                        or any(
                            not isinstance(item, dict)
                            or not all(
                                isinstance(item.get(k), str) for k in ("id", "location", "url")
                            )
                            for item in data
                        )
                    ):
                        raise ValueError("移行元のリポジトリ設定を確認してください")
                    scope = Storage(origin, slot, origin).scope(c)
                    saved = c.execute(
                        "SELECT content FROM preferences WHERE scope=?", (scope,)
                    ).fetchone()
                    if saved and not isinstance(json.loads(saved[0]), dict):
                        raise ValueError("移行元の保存設定を確認してください")
                pending.append((raw is None, env, origin, slot))
        reserved = {slot for _, _, _, slot in pending}
        additions = []
        for _, env, origin, slot in sorted(pending):
            name = _alias(slot, env, taken, reserved)
            taken.add(name)
            additions.append(
                (
                    workspace,
                    name,
                    origin,
                    slot,
                    origin,
                    project_scope.registered_budget(origin, slot),
                )
            )
        # The reserved lock excludes concurrent registrations while another connection
        # reads the pre-migration snapshot. Do not change legacy rows or billing totals.
        snapshot = backup(db) if additions else None
        c.execute(
            "CREATE TABLE IF NOT EXISTS project_refs("
            "workspace TEXT,name TEXT,origin TEXT,slot TEXT,cache TEXT,ledger TEXT,backup TEXT,"
            "PRIMARY KEY(workspace,name),UNIQUE(workspace,origin,slot),UNIQUE(workspace,ledger))"
        )
        c.executemany(
            "INSERT INTO project_refs VALUES(?,?,?,?,?,?,?)",
            [(*row, snapshot) for row in additions],
        )


def lookup(c, workspace, name, origins) -> Storage:
    if origins:
        row = c.execute(
            "SELECT r.origin,r.slot,r.cache,r.ledger,p.name FROM project_refs r "
            "LEFT JOIN projects p ON p.workspace=r.origin AND p.name=r.slot "
            "WHERE r.workspace=? AND r.name=?",
            (workspace, name),
        ).fetchone()
        if row:
            # Never use a cache or a catalog outside the startup workspace and picker boundary.
            if any(k != workspace and k not in origins for k in (row[0], row[2])):
                raise ValueError("移行元のワークスペースを確認してください")
            # A reused ID belongs to the unified workspace. Only the billing key survives.
            if row[4] is None:
                return Storage(workspace, name, workspace, row[3])
            return Storage(*row[:4])
    return Storage(workspace, name, workspace)


def records(c, workspace, origins):
    if not origins:
        return c.execute(
            "SELECT name,content FROM projects WHERE workspace=? ORDER BY name", (workspace,)
        )
    return c.execute(
        "SELECT r.name,p.content FROM project_refs r JOIN projects p "
        "ON p.workspace=r.origin AND p.name=r.slot WHERE r.workspace=? ORDER BY r.name",
        (workspace,),
    )


def bind(c, workspace, name, storage, cache):
    c.execute(
        "INSERT INTO project_refs VALUES(?,?,?,?,?,?,NULL) "
        "ON CONFLICT(workspace,name) DO UPDATE SET cache=excluded.cache,"
        "origin=excluded.origin,slot=excluded.slot",
        (workspace, name, storage.workspace, storage.name, cache, storage.budget),
    )


def report(db, workspace, origins):
    rows = []
    copies = set()
    with closing(sqlite3.connect(db)) as c:
        c.execute("BEGIN")
        refs = c.execute(
            "SELECT name,origin,slot,backup FROM project_refs "
            "WHERE workspace=? AND backup IS NOT NULL ORDER BY name",
            (workspace,),
        ).fetchall()
        counts = {table: _table(c, table) for table in ("layouts", "runs")}
        names = Counter(slot for _, _, slot, _ in refs)
        for name, origin, slot, snapshot in refs:
            copies.add(snapshot)
            if origin not in origins:
                continue
            if not c.execute(
                "SELECT 1 FROM projects WHERE workspace=? AND name=?", (origin, slot)
            ).fetchone():
                continue
            scope = Storage(origin, slot, origin).scope(c)
            rows.append(
                {
                    "id": name,
                    "original_id": slot,
                    "environment": origins[origin],
                    "conflict": names[slot] > 1 or name != slot,
                    **{
                        table: c.execute(
                            f"SELECT COUNT(*) FROM {table} WHERE scope=?", (scope,)
                        ).fetchone()[0]
                        if found
                        else 0
                        for table, found in counts.items()
                    },
                }
            )
    return {
        "version": 1,
        "projects": rows,
        "backup": bool(copies)
        and all(
            item and Path(item).name == item and (db.parent / item).is_file() for item in copies
        ),
    }
