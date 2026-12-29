"""In-memory drawing grants. The MCP side has no diagram write or analysis capability."""

import json
import secrets
import sqlite3
from contextlib import closing, contextmanager
from threading import Lock
from time import monotonic
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from . import diagram_revision, diagram_store
from .diagram_diagnostics import selected_diagnostics
from .layout_store import Id, Model

LIFETIME = 600
HEARTBEAT = 10
Coordinate = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
Size = Annotated[float, Field(gt=0, le=1_000_000)]
Count = Annotated[int, Field(ge=0, lt=2**31)]
Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{16,64}$")]
Targets = Annotated[list[Key], Field(min_length=1, max_length=200)]


class Context(diagram_store.View):
    run_id: diagram_store.RunId
    mode: int = Field(ge=0, le=0)


class Rect(Model):
    id: Id
    x: Coordinate
    y: Coordinate
    width: Size
    height: Size


class Node(Rect):
    kind: Literal["compute", "data", "network", "queue", "service", "group", "other"]
    fixed: bool
    role: Literal["入口", "処理", "保管", "通知", "外部"] | None = None


class Edge(Model):
    source: Id
    target: Id
    status: Literal["confirmed", "conditional", "inferred", "unresolved"]


class Share(Model):
    context: Context
    level: Literal[2]
    aggregated: bool
    stamp: str = Field(min_length=1, max_length=4096)
    nodes: list[Node] = Field(min_length=1, max_length=200)
    edges: list[Edge] = Field(max_length=1000)
    omitted: Count = 0
    unresolved: Count = 0
    include_diagnostics: bool = False


class Revoke(Model):
    share_id: Key


class Poll(Revoke):
    stamp: str = Field(min_length=1, max_length=4096)


class Discard(Poll):
    proposal_id: Key


class Render(Discard):
    nodes: list[Rect] = Field(min_length=1, max_length=200)
    overlaps: Count
    crossings: Count
    blocked: Count = 0
    reason: Literal["protected", "conflict", "unavailable"] | None = None
    omitted: Count = 0


class GetView(Model):
    pass


class ViewKey(Model):
    view_id: Key


class Neighbors(ViewKey):
    ids: Targets
    offset: int = Field(default=0, ge=0, le=1000)


class Move(Model):
    kind: Literal["move"]
    ids: Targets
    dx: float = Field(ge=-10000, le=10000)
    dy: float = Field(ge=-10000, le=10000)


class Arrange(Model):
    kind: Literal["align", "distribute"]
    ids: Targets
    axis: Literal["x", "y"]


class Pin(Model):
    kind: Literal["pin"]
    ids: Targets


class Preview(ViewKey):
    ops: list[Move | Arrange | Pin] = Field(min_length=1, max_length=64)


class Proposal(ViewKey):
    proposal_id: Key


TOOLS = {
    "get_view": (
        GetView,
        "Read selected cards, temporary IDs, view ID and optional classified diagnostic counts.",
    ),
    "inspect_neighborhood": (Neighbors, "Read up to 50 directed links between selected cards."),
    "preview_edits": (
        Preview,
        "Replace the draft with moves, alignment, spacing or pins. Poll get_preview for layout.",
    ),
    "get_preview": (Proposal, "Get measured positions, overlaps, crossings and blocked edits."),
    "submit_proposal": (Proposal, "Submit the measured draft for review. Never saves changes."),
}


def check(ok, status=422):
    if not ok:
        raise HTTPException(status, "図の共有範囲・期限・変更案を確認してください")


def key():
    return secrets.token_urlsafe(16)


class Grant:
    def __init__(self, owner, current, body: Share):
        check(not body.aggregated)
        self.owner = owner
        self.current = current
        self.context = body.context.model_dump()
        self.stamp = body.stamp
        self.share_id = key()
        self.token = secrets.token_urlsafe(32)
        self.client: str | None = None
        self.view_id = key()
        self.level = body.level
        self.omitted = body.omitted
        self.unresolved = body.unresolved
        self.aliases = {n.id: key() for n in body.nodes}
        check(len(self.aliases) == len(body.nodes))
        check(not any(i.startswith(("summary:", "aggregate:")) for i in self.aliases))
        self.original = {alias: original for original, alias in self.aliases.items()}
        self.nodes = {
            self.aliases[n.id]: {
                **n.model_dump(exclude={"id"}, exclude_none=True),
                "id": self.aliases[n.id],
            }
            for n in body.nodes
        }
        self.edges = []
        for edge in body.edges:
            check(edge.source in self.aliases and edge.target in self.aliases)
            self.edges.append(
                {
                    "source": self.aliases[edge.source],
                    "target": self.aliases[edge.target],
                    "status": edge.status,
                }
            )
        self.last_poll = monotonic()
        self.deadline = self.last_poll + LIFETIME
        self.status = "shared"
        self.proposal: str | None = None
        self.ops: list[dict] = []
        self.render: dict = {}

    def poll(self, body):
        """Only the owning browser sees operations translated back to real IDs."""
        if isinstance(body, Discard):
            check(body.proposal_id == self.proposal, 409)
            if isinstance(body, Render):
                check(self.status == "pending", 409)
                ids = {n.id for n in body.nodes}
                check(len(ids) == len(body.nodes) and ids == self.aliases.keys())
                rects = []
                for node in body.nodes:
                    alias = self.aliases[node.id]
                    old = self.nodes[alias]
                    if old["fixed"]:
                        check((node.x, node.y) == (old["x"], old["y"]))
                    rects.append({**node.model_dump(exclude={"id"}), "id": alias})
                self.render = {
                    "nodes": rects,
                    "overlaps": body.overlaps,
                    "crossings": body.crossings,
                    "blocked": body.blocked,
                    "omitted": body.omitted,
                }
                if body.blocked:
                    self.render["reason"] = body.reason or "unavailable"
                self.status = "ready"
            else:
                self.status, self.proposal, self.ops, self.render = "shared", None, [], {}
        self.last_poll = monotonic()
        return {
            "status": self.status,
            "expires_in": int(self.deadline - self.last_poll),
            **({"agent_disconnected": True} if not self.token else {}),
            **({"proposal_id": self.proposal, "ops": self.ops} if self.proposal else {}),
        }

    def validate_ids(self, ids):
        check(len(set(ids)) == len(ids) and set(ids) <= self.nodes.keys())

    def call(self, tool, args):
        check(tool in TOOLS)
        request = TOOLS[tool][0].model_validate(args)
        if isinstance(request, GetView):
            return {
                "view_id": self.view_id,
                "level": self.level,
                "nodes": list(self.nodes.values()),
                "edges": len(self.edges),
                "omitted": self.omitted,
                "unresolved": self.unresolved,
                "allowed": ["move", "align", "distribute", "pin"],
            }
        check(request.view_id == self.view_id, 409)
        if isinstance(request, Neighbors):
            self.validate_ids(request.ids)
            ids = set(request.ids)
            links = [e for e in self.edges if e["source"] in ids or e["target"] in ids]
            end = request.offset + 50
            return {
                "edges": links[request.offset : end],
                "next_offset": end if end < len(links) else None,
                "omitted": self.omitted,
                "unresolved": self.unresolved,
            }
        if isinstance(request, Preview):
            check(self.status in {"shared", "ready"}, 409)
            locked = {k for k, n in self.nodes.items() if n["fixed"]}
            operations = []
            for op in request.ops:
                self.validate_ids(op.ids)
                check(locked.isdisjoint(op.ids))
                if isinstance(op, Arrange):
                    check(len(op.ids) >= (2 if op.kind == "align" else 3))
                elif isinstance(op, Pin):
                    locked.update(op.ids)
                elif isinstance(op, Move):
                    check(op.dx or op.dy)
                operations.append({**op.model_dump(), "ids": [self.original[k] for k in op.ids]})
            self.ops, self.proposal, self.status, self.render = operations, key(), "pending", {}
        else:
            check(request.proposal_id == self.proposal, 409)
            if tool == "submit_proposal":
                check(self.status == "ready" and not self.render["blocked"], 409)
                self.status = "submitted"
        return {"proposal_id": self.proposal, "status": self.status, **self.render}


class Bridge:
    """The launcher has at most one active browser grant, even across projects."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.grant: Grant | None = None

    def disable(self, view_key: str):
        # A rapid opt-out / opt-in must not revive an older grant between polls.
        with self.lock:
            if self.grant and self.grant.context["view_key"] == view_key:
                self.grant = None

    def _check_expiry(self, grant: Grant):
        if monotonic() >= min(grant.deadline, grant.last_poll + HEARTBEAT):
            self.grant = None
            raise HTTPException(409, "図の共有が終了しました")

    def _live(self) -> Grant:
        grant = self.grant
        if grant:
            # A busy database must not let a delayed check revive the browser's lease.
            self._check_expiry(grant)
            if grant.current():
                self._check_expiry(grant)
                return grant
        self.grant = None
        raise HTTPException(409, "図の共有が終了しました")

    @contextmanager
    def submitted(
        self,
        context: dict,
        share_id: str,
        stamp: str,
        proposal_id: str,
        ops: list[dict],
        targets: list[str],
    ):
        """Hold the accepted selection through the browser's storage transaction."""
        with self.lock:
            grant = self._live()
            check(
                grant.status == "submitted"
                and context == grant.context
                and grant.share_id == share_id
                and grant.stamp == stamp
                and grant.proposal == proposal_id
                and ops,
                409,
            )
            # The user can omit steps but cannot modify, reorder, or duplicate them.
            remaining = iter(grant.ops)
            check(all(any(op == source for source in remaining) for op in ops), 409)
            selected = set(targets)
            used = {ident for op in ops for ident in op["ids"]}
            check(len(targets) == len(selected) and used <= selected <= grant.aliases.keys(), 409)
            # The browser's transaction checks the clock again just before commit.
            yield lambda: self._check_expiry(grant)
            # Exceptions include rollback: keep the submission available for a retry.
            self.grant = None

    def browser(self, owner, body, current):
        with self.lock:
            if isinstance(body, Share):
                context = body.context
                summaries = {} if body.include_diagnostics else None
                check(current(context, nodes=body.nodes, summaries=summaries), 409)
                grant = Grant(owner, lambda: current(context), body)
                if summaries:
                    for node, rows in summaries.items():
                        grant.nodes[grant.aliases[node]]["diagnostics"] = rows
                self.grant = grant
                return {"share_id": grant.share_id, "token": grant.token, "expires_in": LIFETIME}
            if not isinstance(body, Poll):
                # An old tab may finish cleanup after consumption or after a new share.
                previous = self.grant
                if previous and previous.owner is owner and previous.share_id == body.share_id:
                    self.grant = None
                return {"status": "revoked"}
            grant = self._live()
            check(grant.owner is owner and grant.share_id == body.share_id, 409)
            if body.stamp != grant.stamp:
                self.grant = None
                raise HTTPException(409, "選択範囲または表示が変わりました")
            if isinstance(body, Discard) and not grant.token and body.proposal_id == grant.proposal:
                # A disconnected agent cannot create another draft on this grant.
                self.grant = None
                raise HTTPException(409, "図の共有が終了しました")
            return grant.poll(body)

    def call(self, token, client, tool, args):
        with self.lock:
            check(self.grant and secrets.compare_digest(self.grant.token, token), 403)
            grant = self._live()
            check(grant.client in (None, client), 403)
            if tool == "disconnect":
                check(grant.client == client, 403)
                if grant.status == "submitted":
                    # The browser may still accept the submission. The old agent
                    # cannot reconnect to it, even with the original bearer token.
                    grant.token = ""
                else:
                    self.grant = None
                return {}
            check(grant.client or tool == "get_view", 409)
            result = grant.call(tool, args)
            grant.client = client
            return result


def _valid_selection(graph, context: Context, edit, nodes: list[Node]) -> bool:
    """The browser can narrow a saved view or protect more cards, never widen it."""
    visible = set(edit.get("external", {}))
    for ident, node in graph["nodes"].items():
        if context.repository and node.get("repository") != context.repository:
            continue
        instances = node.get("tf_instances") if context.instances else None
        if isinstance(instances, list):
            visible.update(instance["id"] for instance in instances)
        else:
            visible.add(ident)
    hidden = set(edit.get("hidden", []))
    visible.difference_update(hidden)
    for group in edit.get("groups", []):
        if group["closed"] and not visible.isdisjoint(group["members"]):
            visible.difference_update(group["members"])
            if group["id"] not in hidden:
                visible.add(group["id"])
    fixed = edit.get("levels", {}).get("2", {})
    return all(n.id in visible and (n.fixed or n.id not in fixed) for n in nodes)


def authorized(
    db, scope, view_key, active, context: Context, *, nodes=None, summaries=None
) -> bool:
    """Recheck registration, explicit opt-in and saved revision on every operation."""
    try:
        if context.view_key != view_key or not active():
            return False
        with closing(sqlite3.connect(db)) as c:
            row = c.execute("SELECT content FROM preferences WHERE scope=?", (scope,)).fetchone()
        if not row or json.loads(row[0]).get("mcp_enabled") is not True:
            return False
        if nodes is None:
            return diagram_store.current(db, scope, view_key, context.model_dump())
        # Resolve the saved working copy only when issuing the grant. Later calls
        # just compare its version and digest, which cover the edit and the graph.
        key = (
            scope,
            context.run_id,
            context.mode,
            context.repository,
            context.instances,
            context.diagram,
        )
        with closing(sqlite3.connect(db)) as c:
            c.execute("BEGIN")
            snapshot = diagram_revision.read(c, key, view_key, with_graph=True)
            state = snapshot.state
            if state["context"] != context.context or state["revision"] != context.revision:
                return False
            graph = snapshot.graph
            if graph is None:
                return False
            edit = state["edit"] or {}
            valid = _valid_selection(graph, context, edit, nodes)
            if valid and summaries is not None:
                ids = {n.id for n in nodes if n.kind != "group"}
                ids.difference_update(edit.get("external", {}))
                ids.difference_update(group["id"] for group in edit.get("groups", []))
                summaries.update(selected_diagnostics(graph, ids))
    except (HTTPException, KeyError, ValueError, TypeError, AttributeError, sqlite3.Error, OSError):
        return False
    check(valid)
    return True
