"""Atomic revisions: snapshot identity, legacy upgrade, action receipts and commits."""

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import NamedTuple, Self

from fastapi import HTTPException

from . import history, layout_store
from .diagram_model import WORK_NAME, Intent, StoredNotes, Update, View
from .layout_store import Edit, decode

_WHERE = "scope=? AND run_id=? AND mode=? AND repository=? AND instances=? AND diagram=?"


class DiagramKey(NamedTuple):
    """SQLite primary key in legacy storage order, also used for the context digest."""

    scope: str
    run_id: int
    mode: int
    repository: str
    instances: bool
    diagram: str

    @classmethod
    def for_view(cls, scope: str, run_id: int, view: View) -> Self:
        return cls(scope, run_id, view.mode, view.repository, view.instances, view.diagram)

    def working_copy(self) -> Self:
        return self._replace(diagram="work")


def initialize(db):
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            "CREATE TABLE IF NOT EXISTS diagrams(scope TEXT,run_id INTEGER,mode INTEGER,repository TEXT,"
            "instances INTEGER,diagram TEXT,revision INTEGER,content TEXT,previous TEXT,applied TEXT,"
            "PRIMARY KEY(scope,run_id,mode,repository,instances,diagram))"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS diagram_actions(scope TEXT,action_id TEXT,run_id INTEGER,"
            "diagram TEXT,request_hash TEXT,detail TEXT,response TEXT,PRIMARY KEY(scope,action_id))"
        )
        fields = {row[1] for row in c.execute("PRAGMA table_info(diagrams)")}
        for column in ("name", "notes", "previous_notes"):
            if column not in fields:
                c.execute(f"ALTER TABLE diagrams ADD COLUMN {column} TEXT")


def serialize(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(value):
    return hashlib.sha256(serialize(value).encode()).hexdigest()


def encode(edit):
    if edit is None:
        return None
    raw = serialize({"version": 1, "edit": edit.model_dump()})
    layout_store.check_size(raw)
    return raw


def _context(source, revision, raw, notes):
    # The old working copy had no attached knowledge. Preserve its undo token.
    return digest_of([source, revision, raw] + ([notes] if notes is not None else []))


def parse_notes(raw):
    if raw is None:
        return {"version": 1, "roles": {}, "intents": [], "changes": [], "evidence": {}}
    try:
        return StoredNotes.model_validate(json.loads(raw)).model_dump()
    except (ValueError, TypeError, RecursionError) as exc:
        raise HTTPException(409, "保存した図の情報を確認してください") from exc


def public(notes):
    return {k: notes[k] for k in ("roles", "intents", "changes")}


def _legacy_notes(c, key: DiagramKey):
    # Read only receipts for this exact default-copy key. Do not rewrite old
    # content, the original response, or its undo token during the upgrade.
    notes = parse_notes(None)
    previous = None
    try:
        for raw, result in c.execute(
            "SELECT detail,response FROM diagram_actions WHERE "
            "scope=? AND run_id=? AND diagram=? ORDER BY rowid",
            (key.scope, key.run_id, key.diagram),
        ):
            response = json.loads(result)
            if (response["mode"], response["repository"], response["instances"]) != (
                key.mode,
                key.repository,
                key.instances,
            ):
                continue
            detail = json.loads(raw)
            if detail["action"] == "apply":
                previous = serialize(notes)
                notes["intents"].append(Intent.model_validate(detail["intent"]).model_dump())
                evidence = detail.get("evidence", {})
                for op in notes["intents"][-1]["operations"]:
                    for node in op["ids"]:
                        if node in evidence:
                            notes["evidence"].setdefault(node, evidence[node])
            elif detail["action"] == "restore":
                notes = parse_notes(previous)
                previous = None
            else:
                notes = parse_notes(None)
                previous = None
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise HTTPException(409, "旧版の操作履歴を確認してください") from exc
    return notes, previous


@dataclass
class Revision:
    state: dict
    source: str
    raw: str | None
    previous: str | None
    notes: dict
    previous_notes: str | None
    edit: Edit | None
    graph: dict | None


def read(
    c: sqlite3.Connection,
    key: tuple[str, int, int, str, bool, str],
    view_key: str,
    *,
    with_graph: bool = False,
    check_only: bool = False,
) -> Revision:
    """Read a single SQLite snapshot, including dependencies outside the diagram."""
    # Keep support for callers passing the original six-column SQLite row.
    key = DiagramKey(*key)
    scope = key.scope
    row = c.execute(
        "SELECT data,partial,stamp FROM runs WHERE scope=? AND id=?", (scope, key.run_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "指定された履歴がありません")
    latest = c.execute("SELECT MAX(id) FROM runs WHERE scope=?", (scope,)).fetchone()[0]
    base = layout_store.read_row(c, (scope, key.mode, key.repository, key.instances))
    annotations = c.execute(
        "SELECT node,kind,label,note FROM annotations WHERE scope=? ORDER BY node,kind", (scope,)
    ).fetchall()
    reviews = c.execute(
        "SELECT digest,decision FROM reviews WHERE scope=? ORDER BY digest", (scope,)
    ).fetchall()
    source = digest_of(
        [
            key.working_copy(),
            view_key,
            latest,
            hashlib.sha256(row[0].encode()).hexdigest(),
            row[1:],
            base,
            annotations,
            reviews,
        ]
    )
    if key.diagram != "work":
        source = digest_of([source, key.diagram])

    # Heartbeats compare the same bytes and CAS inputs, without deserializing edits
    # or loading undo snapshots. The fallback to the default keeps its old digest.
    fields = (
        "revision,content,NULL,applied,name,notes,NULL"
        if check_only
        else "revision,content,previous,applied,name,notes,previous_notes"
    )
    work = c.execute(f"SELECT {fields} FROM diagrams WHERE " + _WHERE, key).fetchone()
    if not work and key.diagram != "work":
        raise HTTPException(404, "該当する図が見つかりません")
    edit = None
    if work:
        revision, raw, previous, applied, name, saved, previous_notes = work
        if not check_only and raw is not None:
            edit = decode(raw)
    else:
        edit = decode(base[1]) if base else None
        revision, raw = 0, encode(edit)
        previous = applied = name = saved = previous_notes = None
    context = _context(source, revision, raw, saved)
    state = {"view_key": view_key, "revision": revision, "context": context}
    if check_only:
        return Revision(state, source, raw, None, {}, None, None, None)
    notes = parse_notes(saved)
    if work and saved is None:
        notes, previous_notes = _legacy_notes(c, key)
    state.update(
        {
            "version": 1,
            "run_id": key.run_id,
            "mode": key.mode,
            "repository": key.repository,
            "instances": key.instances,
            "diagram": key.diagram,
            "name": name or WORK_NAME,
            **public(notes),
            "latest_run": latest,
            "base_revision": base[0] if base else 0,
            "can_restore": applied == context,
            "edit": edit.model_dump() if edit is not None else None,
        }
    )
    graph = None
    if with_graph:
        graph = history.decode(row[0], row[1])
        history.apply_decisions(graph, dict(reviews))
    return Revision(state, source, raw, previous, notes, previous_notes, edit, graph)


def matches(view, state):
    return (
        view.view_key == state["view_key"]
        and view.revision == state["revision"]
        and view.context == state["context"]
    )


def current(db, scope, view_key, context: dict) -> bool:
    """Read-only check for an existing session; the caller verifies its active project."""
    try:
        view = View.model_validate({k: context[k] for k in View.model_fields})
        run = context["run_id"]
        if type(run) is not int or not 0 < run < 2**53:
            return False
        key = DiagramKey.for_view(scope, run, view)
        with closing(sqlite3.connect(db)) as c:
            c.execute("BEGIN")
            return matches(view, read(c, key, view_key, check_only=True).state)
    except (HTTPException, KeyError, TypeError, ValueError, sqlite3.Error):
        return False


def replay(c, scope, body, digest, run_id):
    old = c.execute(
        "SELECT request_hash,response FROM diagram_actions WHERE scope=? AND action_id=?",
        (scope, body.action_id),
    ).fetchone()
    if old:
        if old[0] != digest:
            previous = []
            if isinstance(body, Update) and body.roles is None:
                previous.append(body.model_dump(exclude={"roles"}))
                if not body.grant:
                    previous.append(body.model_dump(exclude={"roles", "grant"}))
                    if body.intent and body.intent.origin == "manual":
                        previous.append(
                            body.model_dump(
                                exclude={"roles": True, "grant": True, "intent": {"origin"}}
                            )
                        )
            if not any(old[0] == digest_of([run_id, value]) for value in previous):
                raise HTTPException(409, "同じ適用IDで異なる変更が保存されています")
        return json.loads(old[1])


def save(
    c,
    key: DiagramKey,
    action_id,
    digest,
    state,
    source,
    content,
    notes,
    detail,
    *,
    prior=None,
    previous_notes=None,
):
    saved = serialize({"version": 1, **notes})
    if len(saved.encode()) > 8_000_000:
        raise HTTPException(413, "保存する図の情報が大きすぎます")
    revision = state["revision"] + 1
    context = _context(source, revision, content, saved)
    apply = detail["action"] == "apply"
    c.execute(
        "INSERT INTO diagrams(scope,run_id,mode,repository,instances,diagram,revision,content,previous,applied,name,notes,previous_notes) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(scope,run_id,mode,repository,instances,diagram) DO UPDATE SET "
        "revision=excluded.revision,content=excluded.content,previous=excluded.previous,applied=excluded.applied,"
        "notes=excluded.notes,previous_notes=excluded.previous_notes",
        (
            *key,
            revision,
            content,
            prior if apply else None,
            context if apply else None,
            state["name"],
            saved,
            previous_notes if apply else None,
        ),
    )
    result = {
        **state,
        **public(notes),
        "action_id": action_id,
        "context": context,
        "revision": revision,
        "edit": decode(content).model_dump() if content is not None else None,
        "can_restore": apply,
    }
    c.execute(
        "INSERT INTO diagram_actions VALUES(?,?,?,?,?,?,?)",
        (key.scope, action_id, key.run_id, key.diagram, digest, serialize(detail), serialize(result)),
    )
    return result
