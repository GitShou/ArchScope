"""Run-specific working diagrams. Layouts remain the independent default view."""

import hashlib
import json
import sqlite3
from contextlib import closing, nullcontext
from typing import Annotated, Literal

from fastapi import HTTPException, Query
from pydantic import Field, model_validator

from . import diagram_transfer, history
from .layout_store import Edit, Group, Id, Mode, Model, Repository, decode

RunId = Annotated[int, Field(ge=1, lt=2**53)]
_UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
ActionId = Annotated[str, Field(pattern="^" + _UUID + "$")]
Diagram = Annotated[str, Field(pattern="^(?:work|d-" + _UUID + ")$")]
Title = Annotated[str, Field(min_length=1, max_length=60)]
WORK_NAME = "作業用コピー"
Ids = Annotated[list[Id], Field(min_length=1, max_length=20000)]
GroupId = Annotated[str, Field(pattern=r"^group-[a-f0-9-]+$", max_length=1024)]
_WHERE = "scope=? AND run_id=? AND mode=? AND repository=? AND instances=? AND diagram=?"


class Move(Model):
    kind: Literal["move"]
    ids: Ids
    dx: float
    dy: float


class Align(Model):
    kind: Literal["align", "distribute"]
    ids: Ids
    axis: Literal["x", "y"]


class Pin(Model):
    kind: Literal["pin", "unpin"]
    ids: Ids


class MakeGroup(Model):
    kind: Literal["group"]
    ids: Ids
    id: GroupId
    name: str = Field(min_length=1, max_length=40)
    closed: bool = False


class Fold(Model):
    kind: Literal["collapse", "expand"]
    ids: Ids
    id: GroupId


Operation = Annotated[Move | Align | Pin | MakeGroup | Fold, Field(discriminator="kind")]


class Intent(Model):
    origin: Literal["manual", "mcp"] = "manual"
    level: int = Field(ge=1, le=4)
    targets: Ids
    operations: list[Operation] = Field(min_length=1, max_length=512)


class View(Model):
    view_key: str
    mode: Mode
    repository: Repository
    instances: bool
    diagram: Diagram
    revision: int = Field(ge=0, lt=2**53)
    context: str = Field(pattern=r"^[a-f0-9]{64}$")


class Submission(Model):
    share_id: str = Field(min_length=1, max_length=128)
    stamp: str = Field(min_length=1, max_length=4096)
    proposal_id: str = Field(min_length=1, max_length=128)


class Update(View):
    grant: Submission | None = None
    version: int = Field(ge=1, le=1)
    action_id: ActionId
    action: Literal["apply", "restore", "manual", "roles"]
    edit: Edit | None = None
    intent: Intent | None = None
    roles: dict[Id, Title] | None = Field(default=None, max_length=20000)

    @model_validator(mode="after")
    def required(self):
        if (self.intent is not None and self.intent.origin == "mcp") != (self.grant is not None):
            raise ValueError("提出された案の識別子を確認してください")
        if (self.action == "roles") != (self.roles is not None):
            raise ValueError("役割名を確認してください")
        if (self.action in ("restore", "roles")) != (self.edit is None) or (
            self.action == "apply"
        ) != (self.intent is not None):
            raise ValueError("操作に必要な編集と配置意図を確認してください")
        return self


class Source(Model):
    run_id: RunId
    diagram: Diagram
    revision: int = Field(ge=0, lt=2**53)
    context: str = Field(pattern=r"^[a-f0-9]{64}$")


class Copy(Model):
    version: int = Field(ge=1, le=1)
    action_id: ActionId
    view_key: str
    mode: Mode
    repository: Repository
    instances: bool
    name: Title
    source: Source
    preview: bool
    target_context: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def required(self):
        self.name = self.name.strip()
        if (
            not self.name
            or self.name == WORK_NAME
            or (not self.preview and not self.target_context)
        ):
            raise ValueError("図の名前とプレビューを確認してください")
        return self


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _content(edit):
    if edit is None:
        return None
    raw = _json({"version": 1, "edit": edit.model_dump()})
    if len(raw.encode("utf-16-le")) > 4_000_000:
        raise HTTPException(413, "編集データが大きすぎます")
    return raw


def _context(source, revision, raw, notes):
    # The old working copy had no attached knowledge. Preserve its undo token.
    return _digest([source, revision, raw] + ([notes] if notes is not None else []))


def _notes(raw):
    if raw is None:
        return {"roles": {}, "intents": [], "changes": [], "evidence": {}}
    try:
        data = json.loads(raw)
        if not all(
            isinstance(data[k], kind)
            for k, kind in (
                ("roles", dict),
                ("intents", list),
                ("changes", list),
                ("evidence", dict),
            )
        ):
            raise ValueError
        return data
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise HTTPException(409, "保存した図の情報を確認してください") from exc


def _public(notes):
    return {k: notes[k] for k in ("roles", "intents", "changes")}


def _legacy_notes(c, key):
    # Read only receipts for this exact default-copy key. Do not rewrite old
    # content, the original response, or its undo token during the upgrade.
    scope, run, mode, repository, instances, diagram = key
    notes = _notes(None)
    previous = None
    try:
        for raw, result in c.execute(
            "SELECT detail,response FROM diagram_actions WHERE "
            "scope=? AND run_id=? AND diagram=? ORDER BY rowid",
            (scope, run, diagram),
        ):
            response = json.loads(result)
            if (response["mode"], response["repository"], response["instances"]) != (
                mode,
                repository,
                instances,
            ):
                continue
            detail = json.loads(raw)
            if detail["action"] == "apply":
                previous = _json(notes)
                notes["intents"].append(Intent.model_validate(detail["intent"]).model_dump())
                notes["evidence"].update(detail.get("evidence", {}))
            elif detail["action"] == "restore":
                notes = _notes(previous)
                previous = None
            else:
                notes = _notes(None)
                previous = None
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise HTTPException(409, "旧版の操作履歴を確認してください") from exc
    return notes, previous


def _read(c, key, view_key):
    """Read a single SQLite snapshot, including dependencies outside the diagram."""
    scope, run, mode, repository, instances, diagram = key
    row = c.execute(
        "SELECT data,partial,stamp FROM runs WHERE scope=? AND id=?", (scope, run)
    ).fetchone()
    if not row:
        raise HTTPException(404, "指定された履歴がありません")
    latest = c.execute("SELECT MAX(id) FROM runs WHERE scope=?", (scope,)).fetchone()[0]
    base = c.execute(
        "SELECT revision,content FROM layouts WHERE scope=? AND mode=? AND repository=? AND instances=?",
        (scope, mode, repository, instances),
    ).fetchone()
    base_edit = decode(base[1]) if base else None
    annotations = c.execute(
        "SELECT node,kind,label,note FROM annotations WHERE scope=? ORDER BY node,kind", (scope,)
    ).fetchall()
    reviews = c.execute(
        "SELECT digest,decision FROM reviews WHERE scope=? ORDER BY digest", (scope,)
    ).fetchall()
    source = _digest(
        [
            (*key[:-1], "work"),
            view_key,
            latest,
            hashlib.sha256(row[0].encode()).hexdigest(),
            row[1:],
            base,
            annotations,
            reviews,
        ]
    )
    if diagram != "work":
        source = _digest([source, diagram])
    work = c.execute(
        "SELECT revision,content,previous,applied,name,notes,previous_notes FROM diagrams WHERE "
        + _WHERE,
        key,
    ).fetchone()
    if not work and diagram != "work":
        raise HTTPException(404, "該当する図が見つかりません")
    revision, raw, previous, applied, name, saved, previous_notes = work or (
        0,
        _content(base_edit),
        None,
        None,
        None,
        None,
        None,
    )
    context = _context(source, revision, raw, saved)
    notes = _notes(saved)
    if work and saved is None:
        notes, previous_notes = _legacy_notes(c, key)
    state = {
        "version": 1,
        "view_key": view_key,
        "run_id": run,
        "mode": mode,
        "repository": repository,
        "instances": instances,
        "diagram": diagram,
        "name": name or WORK_NAME,
        **_public(notes),
        "revision": revision,
        "latest_run": latest,
        "base_revision": base[0] if base else 0,
        "context": context,
        "can_restore": applied == context,
        "edit": decode(raw).model_dump() if raw is not None else None,
    }
    return state, source, raw, previous, notes, previous_notes


def _matches(view, state):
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
        key = (scope, run, view.mode, view.repository, view.instances, view.diagram)
        with closing(sqlite3.connect(db)) as c:
            c.execute("BEGIN")
            return _matches(view, _read(c, key, view_key)[0])
    except (HTTPException, KeyError, TypeError, ValueError, sqlite3.Error):
        return False


def _check(ok):
    if not ok:
        raise HTTPException(422, "選択範囲と編集操作、変更箇所の対応を確認してください")


def _changes(before, after, intent):
    """Coordinates come from the UI. Verify the declared write set and group operations."""
    selected = set(intent.targets)
    ids = set()
    groups = {g.id: g for g in before.groups}
    members = {i for g in before.groups for i in g.members}
    hidden = set(before.hidden) | {i for g in before.groups if g.closed for i in g.members}
    hidden.update(g.id for g in before.groups if not g.closed)
    pins = {**before.levels, "4": before.pins}
    active = pins.get(str(intent.level), {})
    locked = set(active)
    other = {k for level, row in pins.items() if level != str(intent.level) for k in row}
    unlocked = set()
    statuses = {}
    for op in intent.operations:
        targets = set(op.ids)
        _check(len(targets) == len(op.ids) and targets <= selected and targets.isdisjoint(hidden))
        if isinstance(op, (MakeGroup, Fold)):
            _check(targets.isdisjoint(locked) and targets.isdisjoint(other))
        if isinstance(op, MakeGroup):
            name = op.name.strip()
            _check(
                len(targets) >= 2
                and name
                and all(g.name != name for g in groups.values())
                and op.id not in groups
                and op.id not in locked
                and op.id not in other
                and op.id not in hidden
                and targets.isdisjoint(members)
                and targets.isdisjoint(groups)
            )
            groups[op.id] = Group(id=op.id, members=op.ids, name=name, closed=op.closed)
            members.update(targets)
            if op.closed:
                hidden.update(targets)
        elif isinstance(op, Fold):
            previous = groups.get(op.id)
            closed = op.kind == "collapse"
            _check(
                previous
                and previous.closed != closed
                and targets == (set(previous.members) if closed else {op.id})
            )
            groups[op.id] = previous.model_copy(update={"closed": closed})
            hidden.update(targets)
        else:
            if isinstance(op, Align):
                _check(len(targets) >= (2 if op.kind == "align" else 3))
            if isinstance(op, Move) and (op.dx or op.dy):
                _check(targets.isdisjoint(locked))
            if op.kind == "unpin":
                locked.difference_update(targets)
                unlocked.update(targets)
            elif op.kind == "pin":
                locked.update(targets)
            statuses.update(dict.fromkeys(targets, op.kind))
            ids.update(targets)
    _check(list(groups.values()) == after.groups)
    for field in ("hidden", "muted", "added", "external"):
        _check(getattr(before, field) == getattr(after, field))
    for level in (1, 2, 3, 4):
        a = before.pins if level == 4 else before.levels.get(str(level), {})
        b = after.pins if level == 4 else after.levels.get(str(level), {})
        changed = {i for i in a.keys() | b.keys() if a.get(i) != b.get(i)}
        if changed:
            _check(level == intent.level and changed <= ids)
            _check(changed.isdisjoint(active.keys() - unlocked))
        if level == intent.level:
            for key, kind in statuses.items():
                if kind in {"pin", "unpin"}:
                    _check((key in b) == (kind == "pin"))


def _evidence(graph, body, before):
    """Keep identity, ownership and incident relation fingerprints, not raw source data."""
    selected = set(body.roles if body.roles is not None else body.intent.targets)
    material = diagram_transfer.identities(graph, body.repository, body.instances)
    targets = {
        i: material[i] for i in selected if i in material and not material[i].get("ambiguous")
    }
    for g in before.groups:
        if g.id in selected:
            targets[g.id] = {"type": "group", "members": g.members}
    for name in before.external:
        if name in selected:
            targets[name] = {"type": "external"}
    _check(selected == targets.keys())
    return targets


def _replay(c, scope, body, digest, run_id):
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
            if not any(old[0] == _digest([run_id, value]) for value in previous):
                raise HTTPException(409, "同じ適用IDで異なる変更が保存されています")
        return json.loads(old[1])


def _save(
    c,
    key,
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
    scope, run, *_, diagram = key
    saved = _json(notes)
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
        **_public(notes),
        "action_id": action_id,
        "context": context,
        "revision": revision,
        "edit": decode(content).model_dump() if content is not None else None,
        "can_restore": apply,
    }
    c.execute(
        "INSERT INTO diagram_actions VALUES(?,?,?,?,?,?,?)",
        (scope, action_id, run, diagram, digest, _json(detail), _json(result)),
    )
    return result


def register(app, db, scope, view_key, begin_write, *, bridge=None):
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

    @app.get("/api/diagrams/{run_id}")
    def read(
        run_id: RunId,
        mode: Annotated[Mode, Query()],
        repository: Repository = "",
        instances: bool = False,
        diagram: Diagram = "work",
    ):
        with closing(sqlite3.connect(db)) as c:
            c.execute("BEGIN")
            return _read(c, (scope, run_id, mode, repository, instances, diagram), view_key)[0]

    @app.get("/api/diagram-actions/{action_id}")
    def receipt(action_id: ActionId):
        with closing(sqlite3.connect(db)) as c:
            row = c.execute(
                "SELECT response FROM diagram_actions WHERE scope=? AND action_id=?",
                (scope, action_id),
            ).fetchone()
        if not row:
            raise HTTPException(404, "この適用IDの保存記録はありません")
        return json.loads(row[0])

    @app.get("/api/diagrams/{run_id}/list")
    def available(
        run_id: RunId,
        mode: Annotated[Mode, Query()],
        repository: Repository = "",
        instances: bool = False,
    ):
        with closing(sqlite3.connect(db)) as c:
            c.execute("BEGIN")
            if not c.execute(
                "SELECT 1 FROM runs WHERE id=? AND scope=?", (run_id, scope)
            ).fetchone():
                raise HTTPException(404, "指定された履歴がありません")
            rows = c.execute(
                "SELECT run_id,diagram,name,revision FROM diagrams d "
                "WHERE scope=? AND run_id<=? AND mode=? AND repository=? AND instances=? "
                "AND EXISTS (SELECT 1 FROM runs r WHERE r.scope=d.scope AND r.id=d.run_id) "
                "ORDER BY run_id DESC,name,diagram",
                (scope, run_id, mode, repository, instances),
            )
            return {
                "diagrams": [
                    {
                        "run_id": run,
                        "diagram": diagram,
                        "name": name or WORK_NAME,
                        "revision": revision,
                    }
                    for run, diagram, name, revision in rows
                ]
            }

    @app.post("/api/diagrams/{run_id}")
    def duplicate(run_id: RunId, body: Copy):
        if body.view_key != view_key or run_id < body.source.run_id:
            raise HTTPException(409, "移行元のプロジェクトと解析回を確認してください")
        digest = _digest([run_id, body.model_dump()])
        selection = (body.mode, body.repository, body.instances)
        source_key = (scope, body.source.run_id, *selection, body.source.diagram)
        target_key = (scope, run_id, *selection)
        diagram = "d-" + body.action_id
        with closing(sqlite3.connect(db)) as c, c:
            if body.preview:
                c.execute("BEGIN")
            else:
                begin_write(c)
                if old := _replay(c, scope, body, digest, run_id):
                    return old
            source, _, content, _, notes, _ = _read(c, source_key, view_key)
            if (
                body.source.revision != source["revision"]
                or body.source.context != source["context"]
            ):
                raise HTTPException(409, "元の図が変更されました。再読み込みしてください")
            if c.execute(
                "SELECT 1 FROM diagrams WHERE scope=? AND run_id=? AND mode=? AND repository=? AND instances=? AND name=?",
                (*target_key, body.name),
            ).fetchone():
                raise HTTPException(409, "同じ名前の図があります。別の名前を指定してください")
            target, baseline, *_ = _read(c, (*target_key, "work"), view_key)
            token = _digest([body.name, source["context"], target["context"]])
            if not body.preview and body.target_context != token:
                raise HTTPException(409, "引き継ぎ先が変更されました。再度確認してください")
            if run_id != body.source.run_id:
                graph = history.load(db, scope, body.source.run_id, details=True)
                current_graph = history.load(db, scope, run_id, details=True)
                edit, notes = diagram_transfer.transfer(
                    graph, current_graph, source["edit"], notes, body.repository, body.instances
                )
                content = _content(Edit.model_validate(edit))
            else:
                notes["changes"] = []
            target.update(
                name=body.name, diagram=diagram, revision=0, can_restore=False, target_context=token
            )
            if body.preview:
                return {
                    **target,
                    **_public(notes),
                    "edit": decode(content).model_dump() if content is not None else None,
                }
            return _save(
                c,
                (*target_key, diagram),
                body.action_id,
                digest,
                target,
                _digest([baseline, diagram]),
                content,
                notes,
                {"action": "copy", "source": body.source.model_dump()},
            )

    @app.put("/api/diagrams/{run_id}")
    def write(run_id: RunId, body: Update):
        if body.view_key != view_key:
            raise HTTPException(409, "プロジェクトが変更されました。再読み込みしてください")
        key = (scope, run_id, body.mode, body.repository, body.instances, body.diagram)
        detail: dict = {"action": body.action, "context": body.context}
        if body.intent:
            detail["intent"] = body.intent.model_dump()
            if len(_json(detail).encode()) > 2_000_000:
                raise HTTPException(413, "操作数または対象が多すぎます")
        content = _content(body.edit)
        digest = _digest([run_id, body.model_dump()])
        approval = nullcontext()
        if body.grant:
            # A committed receipt survives expiry or revocation. Never apply it twice.
            with closing(sqlite3.connect(db)) as saved:
                if old := _replay(saved, scope, body, digest, run_id):
                    return old
            if not bridge or not body.intent or body.intent.level != 2:
                raise HTTPException(409, "共有中の図と提案が一致しません")
            approval = bridge.submitted(
                {"run_id": run_id, **body.model_dump(include=set(View.model_fields))},
                body.grant.share_id,
                body.grant.stamp,
                body.grant.proposal_id,
                [op.model_dump() for op in body.intent.operations],
                body.intent.targets,
            )
        # The MCP tools acquire the bridge before opening a database transaction.
        with approval, closing(sqlite3.connect(db)) as c, c:
            begin_write(c)
            if body.grant:
                prefs = c.execute(
                    "SELECT content FROM preferences WHERE scope=?", (scope,)
                ).fetchone()
                if not prefs or json.loads(prefs[0]).get("mcp_enabled") is not True:
                    raise HTTPException(409, "共有設定が変更されました")
            if old := _replay(c, scope, body, digest, run_id):
                return old
            state, source, prior, previous, notes, previous_notes = _read(c, key, view_key)
            if not _matches(body, state):
                raise HTTPException(409, "図または解析結果が変更されました。再読み込みしてください")
            saved = _json(notes)
            if body.action == "restore":
                if not state["can_restore"]:
                    raise HTTPException(409, "この版を復元できません")
                content = previous
                notes = _notes(previous_notes)
            elif body.intent or body.roles is not None:
                before = decode(prior) if prior else Edit(pins={}, hidden=[], muted=[], added=[])
                if body.intent:
                    _changes(before, body.edit, body.intent)
                    notes["intents"].append(body.intent.model_dump())
                else:
                    content = prior
                    roles = {i: role.strip() for i, role in (body.roles or {}).items()}
                    _check(all(roles.values()))
                    notes["roles"] = roles
                graph = history.load(db, scope, run_id, details=True)
                detail["evidence"] = _evidence(graph, body, before)
                notes["evidence"].update(detail["evidence"])
            else:
                notes["intents"] = []
            return _save(
                c,
                key,
                body.action_id,
                digest,
                state,
                source,
                content,
                notes,
                detail,
                prior=prior,
                previous_notes=saved,
            )
