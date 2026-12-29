"""Run-specific working diagrams. Layouts remain the independent default view."""

import json
import sqlite3
from contextlib import closing, nullcontext
from typing import Annotated

from fastapi import HTTPException, Query

from . import diagram_revision as revisions
from . import diagram_transfer
from .diagram_model import (
    WORK_NAME,
    ActionId,
    Copy,
    Diagram,
    RunId,
    Update,
    View,
    capture,
    update_notes,
)
from .diagram_revision import DiagramKey, current
from .layout_store import Edit, Mode, Repository

__all__ = ["RunId", "Update", "View", "current", "read_view", "register"]


def read_view(c, key: DiagramKey, view_key):
    """Return this diagram in the caller's SQLite snapshot."""
    return revisions.read(c, key, view_key).state


def register(app, db, scope, view_key, begin_write, *, bridge=None):
    revisions.initialize(db)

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
            key = DiagramKey(scope, run_id, mode, repository, instances, diagram)
            return read_view(c, key, view_key)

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
        digest = revisions.digest_of([run_id, body.model_dump()])
        source_key = DiagramKey(
            scope, body.source.run_id, body.mode, body.repository, body.instances, body.source.diagram
        )
        diagram = "d-" + body.action_id
        target_key = source_key._replace(run_id=run_id, diagram=diagram)
        with closing(sqlite3.connect(db)) as c, c:
            if body.preview:
                c.execute("BEGIN")
            else:
                begin_write(c)
                if old := revisions.replay(c, scope, body, digest, run_id):
                    return old
            transfer = run_id != body.source.run_id
            origin = revisions.read(c, source_key, view_key, with_graph=True)
            source, content, notes = origin.state, origin.raw, origin.notes
            if (
                body.source.revision != source["revision"]
                or body.source.context != source["context"]
            ):
                raise HTTPException(409, "元の図が変更されました。再読み込みしてください")
            if c.execute(
                "SELECT 1 FROM diagrams WHERE scope=? AND run_id=? AND mode=? AND repository=? AND instances=? AND name=?",
                (scope, run_id, body.mode, body.repository, body.instances, body.name),
            ).fetchone():
                raise HTTPException(409, "同じ名前の図があります。別の名前を指定してください")
            destination = target_key.working_copy()
            base = (
                origin
                if destination == source_key
                else revisions.read(c, destination, view_key, with_graph=transfer)
            )
            target = base.state.copy()
            token = revisions.digest_of([body.name, source["context"], target["context"]])
            if not body.preview and body.target_context != token:
                raise HTTPException(409, "引き継ぎ先が変更されました。再度確認してください")
            edit = source["edit"]
            assert origin.graph is not None
            if transfer:
                assert base.graph is not None
                edit, notes = diagram_transfer.transfer(
                    origin.graph, base.graph, edit, notes, body.repository, body.instances
                )
                content = revisions.encode(Edit.model_validate(edit))
            else:
                notes["changes"] = []
                if edit or notes["roles"]:
                    capture(
                        notes,
                        edit,
                        diagram_transfer.identities(origin.graph, body.repository, body.instances),
                    )
            target.update(
                name=body.name, diagram=diagram, revision=0, can_restore=False, target_context=token
            )
            if body.preview:
                return {
                    **target,
                    **revisions.public(notes),
                    "edit": edit,
                }
            return revisions.save(
                c,
                target_key,
                body.action_id,
                digest,
                target,
                revisions.digest_of([base.source, diagram]),
                content,
                notes,
                {"action": "copy", "source": body.source.model_dump()},
            )

    @app.put("/api/diagrams/{run_id}")
    def write(run_id: RunId, body: Update):
        if body.view_key != view_key:
            raise HTTPException(409, "プロジェクトが変更されました。再読み込みしてください")
        key = DiagramKey.for_view(scope, run_id, body)
        detail: dict = {"action": body.action, "context": body.context}
        if body.intent:
            detail["intent"] = body.intent.model_dump()
            if len(revisions.serialize(detail).encode()) > 2_000_000:
                raise HTTPException(413, "操作数または対象が多すぎます")
        content = revisions.encode(body.edit)
        digest = revisions.digest_of([run_id, body.model_dump()])
        approval = nullcontext()
        if body.grant:
            # A committed receipt survives expiry or revocation. Never apply it twice.
            with closing(sqlite3.connect(db)) as receipts:
                if old := revisions.replay(receipts, scope, body, digest, run_id):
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
        with approval as recheck, closing(sqlite3.connect(db)) as c, c:
            begin_write(c)
            if body.grant:
                prefs = c.execute(
                    "SELECT content FROM preferences WHERE scope=?", (scope,)
                ).fetchone()
                if not prefs or json.loads(prefs[0]).get("mcp_enabled") is not True:
                    raise HTTPException(409, "共有設定が変更されました")
            if old := revisions.replay(c, scope, body, digest, run_id):
                return old
            needs_graph = body.action != "restore"
            snapshot = revisions.read(c, key, view_key, with_graph=needs_graph)
            state, notes = snapshot.state, snapshot.notes
            if not revisions.matches(body, state):
                raise HTTPException(409, "図または解析結果が変更されました。再読み込みしてください")
            saved = revisions.serialize(notes) if body.intent else None
            if body.action == "restore":
                if not state["can_restore"]:
                    raise HTTPException(409, "この版を復元できません")
                content = snapshot.previous
                notes = revisions.parse_notes(snapshot.previous_notes)
            else:
                assert snapshot.graph is not None
                anchors = update_notes(snapshot.graph, notes, body, snapshot.edit)
                if body.action != "manual":
                    detail["evidence"] = anchors
                if body.roles is not None:
                    content = snapshot.raw
            result = revisions.save(
                c,
                key,
                body.action_id,
                digest,
                state,
                snapshot.source,
                content,
                notes,
                detail,
                prior=snapshot.raw,
                previous_notes=saved,
            )
            if recheck:
                # A slow write can outlast the grant. Roll back the receipt and
                # the edit together while still holding the bridge and SQLite locks.
                recheck()
            return result
