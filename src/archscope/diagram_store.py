"""Run-specific working diagrams. Layouts remain the independent default view."""

import hashlib
import json
import sqlite3
from contextlib import closing, nullcontext
from typing import Annotated, Literal

from fastapi import HTTPException, Query
from pydantic import Field, model_validator

from . import history
from .layout_store import Edit, Group, Id, Mode, Model, Repository, decode

RunId = Annotated[int, Field(ge=1, lt=2**53)]
ActionId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")]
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
    diagram: Literal["work"]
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
    action: Literal["apply", "restore", "manual"]
    edit: Edit | None = None
    intent: Intent | None = None

    @model_validator(mode="after")
    def required(self):
        if (self.intent is not None and self.intent.origin == "mcp") != (self.grant is not None):
            raise ValueError("提出された案の識別子を確認してください")
        if (self.action == "restore") != (self.edit is None) or (self.action == "apply") != (
            self.intent is not None
        ):
            raise ValueError("操作に必要な編集と配置意図を確認してください")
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
            key,
            view_key,
            latest,
            hashlib.sha256(row[0].encode()).hexdigest(),
            row[1:],
            base,
            annotations,
            reviews,
        ]
    )
    work = c.execute(
        "SELECT revision,content,previous,applied FROM diagrams WHERE " + _WHERE, key
    ).fetchone()
    revision, raw, previous, applied = work or (0, _content(base_edit), None, None)
    context = _digest([source, revision, raw])
    state = {
        "version": 1,
        "view_key": view_key,
        "run_id": run,
        "mode": mode,
        "repository": repository,
        "instances": instances,
        "diagram": diagram,
        "revision": revision,
        "latest_run": latest,
        "base_revision": base[0] if base else 0,
        "context": context,
        "can_restore": applied == context,
        "edit": decode(raw).model_dump() if raw is not None else None,
    }
    return state, source, raw, previous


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
    selected = set(body.intent.targets)
    targets = {}
    base = {}
    for key, node in graph["nodes"].items():
        if body.repository and node.get("repository") != body.repository:
            continue
        instances = node.get("tf_instances") if body.instances else None
        for target in [k["id"] for k in instances] if isinstance(instances, list) else [key]:
            if target in selected:
                base[target] = key
                targets[target] = {
                    k: node.get(k) for k in ("type", "repository", "stack_id", "logical_id")
                }
    for g in before.groups:
        if g.id in selected:
            targets[g.id] = {"type": "group", "members": g.members}
    for name in before.external:
        if name in selected:
            targets[name] = {"type": "external"}
    _check(selected == targets.keys())
    links = {k: [] for k in base.values()}
    for edge in graph["edges"]:
        endpoints = {edge["source_id"], edge["target_id"]} & links.keys()
        if endpoints:
            digest = _digest(edge)
            for key in endpoints:
                links[key].append(digest)
    fingerprints = {k: _digest(sorted(v)) for k, v in links.items()}
    for name, key in base.items():
        targets[name].update(node=key, relations=fingerprints[key])
    return targets


def register(app, db, scope, view_key, begin_write, *, bridge=None):
    with closing(sqlite3.connect(db)) as c, c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS diagrams(scope TEXT,run_id INTEGER,mode INTEGER,repository TEXT,"
            "instances INTEGER,diagram TEXT,revision INTEGER,content TEXT,previous TEXT,applied TEXT,"
            "PRIMARY KEY(scope,run_id,mode,repository,instances,diagram))"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS diagram_actions(scope TEXT,action_id TEXT,run_id INTEGER,"
            "diagram TEXT,request_hash TEXT,detail TEXT,response TEXT,PRIMARY KEY(scope,action_id))"
        )

    @app.get("/api/diagrams/{run_id}")
    def read(
        run_id: RunId,
        mode: Annotated[Mode, Query()],
        repository: Repository = "",
        instances: bool = False,
        diagram: Literal["work"] = "work",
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
            # Receipts outlive a single-use grant. Never repeat a successful write.
            with closing(sqlite3.connect(db)) as saved:
                receipt_row = saved.execute(
                    "SELECT request_hash,response FROM diagram_actions WHERE scope=? AND action_id=?",
                    (scope, body.action_id),
                ).fetchone()
                if receipt_row:
                    if receipt_row[0] != digest:
                        raise HTTPException(409, "同じ適用IDで異なる変更が保存されています")
                    return json.loads(receipt_row[1])
            if not bridge or not body.intent or body.intent.level != 2:
                raise HTTPException(409, "共有中の図と提案が一致しません")
            approval = bridge.submitted(
                {"run_id": run_id, **body.model_dump(include=set(View.model_fields))},
                body.grant.share_id, body.grant.stamp, body.grant.proposal_id,
                [op.model_dump() for op in body.intent.operations], body.intent.targets,
            )
        # Use the same lock ordering as the MCP tools: bridge first, then SQLite.
        with approval, closing(sqlite3.connect(db)) as c, c:
            begin_write(c)
            if body.grant:
                prefs = c.execute("SELECT content FROM preferences WHERE scope=?", (scope,)).fetchone()
                if not prefs or json.loads(prefs[0]).get("mcp_enabled") is not True:
                    raise HTTPException(409, "共有設定が変更されました")
            old = c.execute(
                "SELECT request_hash,response FROM diagram_actions WHERE scope=? AND action_id=?",
                (scope, body.action_id),
            ).fetchone()
            if old:
                if old[0] != digest:
                    raise HTTPException(409, "同じ適用IDで異なる変更が保存されています")
                return json.loads(old[1])
            state, source, prior, previous = _read(c, key, view_key)
            if not _matches(body, state):
                raise HTTPException(409, "図または解析結果が変更されました。再読み込みしてください")
            if body.action == "restore":
                if not state["can_restore"]:
                    raise HTTPException(409, "この版を復元できません")
                content = previous
            elif body.intent:
                before = decode(prior) if prior else Edit(pins={}, hidden=[], muted=[], added=[])
                _changes(before, body.edit, body.intent)
                graph = history.load(db, scope, run_id)
                detail["evidence"] = _evidence(graph, body, before)
            revision = body.revision + 1
            context = _digest([source, revision, content])
            apply = body.action == "apply"
            c.execute(
                "INSERT INTO diagrams VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(scope,run_id,mode,repository,instances,diagram) DO UPDATE SET "
                "revision=excluded.revision,content=excluded.content,previous=excluded.previous,applied=excluded.applied",
                (*key, revision, content, prior if apply else None, context if apply else None),
            )
            result = {
                **state,
                "action_id": body.action_id,
                "context": context,
                "revision": revision,
                "edit": decode(content).model_dump() if content is not None else None,
                "can_restore": apply,
            }
            c.execute(
                "INSERT INTO diagram_actions VALUES(?,?,?,?,?,?,?)",
                (scope, body.action_id, run_id, body.diagram, digest, _json(detail), _json(result)),
            )
        return result
