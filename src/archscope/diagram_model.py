"""Contracts and write-set checks for the diagram editor and submitted proposals."""

from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from . import diagram_transfer
from .layout_store import Edit, Group, Id, Mode, Model, Repository

RunId = Annotated[int, Field(ge=1, lt=2**53)]
_UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
ActionId = Annotated[str, Field(pattern="^" + _UUID + "$")]
Diagram = Annotated[str, Field(pattern="^(?:work|d-" + _UUID + ")$")]
Title = Annotated[str, Field(min_length=1, max_length=60)]
WORK_NAME = "作業用コピー"
Ids = Annotated[list[Id], Field(min_length=1, max_length=20000)]
GroupId = Annotated[str, Field(pattern=r"^group-[a-f0-9-]+$", max_length=1024)]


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


class Change(Model):
    id: str
    status: Literal[
        "added",
        "removed",
        "renamed",
        "merged",
        "split",
        "partial",
        "changed",
        "held",
        "ambiguous",
        "applied",
    ]
    reason: str
    candidates: list[str]


class StoredNotes(Model):
    # Legacy named copies predate explicit notes versioning.
    version: int = Field(default=1, ge=1, le=1)
    roles: dict[Id, Title]
    intents: list[Intent]
    changes: list[Change]
    evidence: dict[Id, dict]


def _check(ok):
    if not ok:
        raise HTTPException(422, "選択範囲と編集操作、変更箇所の対応を確認してください")


def _validate_changes(before, after, intent):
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


def _evidence(material, body, before):
    """Keep identity, ownership and incident relation fingerprints, not raw source data."""
    selected = set(body.roles if body.roles is not None else body.intent.targets)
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
    # Validate the complete selection, but only anchor nodes used by this action.
    if body.intent:
        return {i: targets[i] for op in body.intent.operations for i in op.ids}
    return targets


def capture(notes: dict, edit: dict | None, material: dict) -> None:
    """Keep old proof while any placement, group or role still depends on it."""
    active = diagram_transfer.edited_nodes(edit or {}, notes["roles"])
    prior = notes["evidence"]
    notes["evidence"] = {
        i: prior[i] if i in prior else material[i] for i in active if i in prior or i in material
    }


def update_notes(graph: dict, notes: dict, body: Update, before: Edit | None) -> dict:
    """Validate edits and anchor them independently of later selections."""
    before = before or Edit(pins={}, hidden=[], muted=[], added=[])
    material = diagram_transfer.identities(graph, body.repository, body.instances)
    # Older versions saved the whole selection, including released placements.
    retained = diagram_transfer.edited_nodes(before.model_dump(), notes["roles"])
    notes["evidence"] = {i: p for i, p in notes["evidence"].items() if i in retained}
    if body.intent:
        _validate_changes(before, body.edit, body.intent)
        notes["intents"].append(body.intent.model_dump())
    elif body.roles is not None:
        roles = {i: role.strip() for i, role in body.roles.items()}
        _check(all(roles.values()))
        notes["roles"] = roles
    else:
        notes["intents"] = []
    anchors = _evidence(material, body, before) if body.action != "manual" else {}
    capture(notes, (body.edit or before).model_dump(), material)
    return anchors
