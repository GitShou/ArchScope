"""Stdio and ASGI clients drive one local, synthetic diagram. No sockets or subprocesses."""

import io
import json
import sqlite3
from contextlib import closing
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from archscope import diagram_grant, diagram_mcp, diagram_store, history, layout_store

SCOPE = "registered:SECRET:project:2"
VIEW = "a" * 64
PAGE = "/p/site/api"
DIAGRAM = PAGE + "/diagrams/1"
MCP = PAGE + "/mcp/"
CLIENT = "X" * 43
A, B = "SECRET-bucket", "SECRET-queue"
NODES = [
    {"id": A, "x": 20, "y": 0, "width": 20, "height": 20, "kind": "data", "fixed": False},
    {"id": B, "x": 70, "y": 0, "width": 20, "height": 20, "kind": "queue", "fixed": True},
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    for name in ("boto3.Session", "http.client.HTTPConnection", "subprocess.Popen"):
        monkeypatch.setattr(name, Mock(side_effect=AssertionError("external access")))
    db = tmp_path / "test.sqlite"
    graph = {
        "metadata": {"repositories": ["repo"]},
        "nodes": {
            k: {"type": "AWS::S3::Bucket", "repository": "repo", "logical_id": k}
            for k in (A, B, "SECRET-outside")
        },
        "edges": [{"source_id": A, "target_id": B, "status": "conditional", "kind": "read"}],
    }
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY,scope,stamp,count,partial,data)")
        c.execute("CREATE TABLE annotations(scope,node,kind,label,note)")
        c.execute("CREATE TABLE reviews(scope,digest,decision)")
        c.execute("CREATE TABLE preferences(scope PRIMARY KEY,content)")
        c.execute("INSERT INTO runs VALUES(1,?,1,3,0,?)", (SCOPE, history.encode(graph)))
        c.execute("INSERT INTO preferences VALUES(?,?)", (SCOPE, '{"mcp_enabled": true}'))
        c.execute("INSERT INTO annotations VALUES(?,?,'test','SECRET','hidden')", (SCOPE, A))
    root, child = FastAPI(), FastAPI()
    bridge = diagram_mcp.register(root)
    root.state.bridge = bridge
    active = Mock(return_value=True)

    def begin(c):
        c.execute("BEGIN IMMEDIATE")

    layout_store.register(child, db, SCOPE, VIEW, begin)
    diagram_store.register(child, db, SCOPE, VIEW, begin, bridge=bridge)
    diagram_mcp.register(child, bridge=bridge, db=db, scope=SCOPE, view_key=VIEW, active=active)
    root.mount("/p/site", child)
    with TestClient(root) as ui:
        state = ui.get(DIAGRAM + "?mode=0").raise_for_status().json()
        body = {
            "stamp": "SECRET-current-filter",
            "level": 2,
            "aggregated": False,
            "nodes": NODES,
            "edges": [{"source": A, "target": B, "status": "conditional"}],
            "omitted": 1,
            "context": {key: state[key] for key in diagram_grant.Context.model_fields},
        }
        yield ui, body, db, active


def share(project):
    ui, body, _, _ = project
    answer = ui.post(MCP + "share", json=body).raise_for_status().json()
    headers = {"Authorization": "Bearer " + answer["token"], "X-Archscope-Client": CLIENT}
    poll = {"stamp": body["stamp"], "share_id": answer["share_id"]}

    def call(tool, arguments=None, *, status=200, credentials=None):
        reply = ui.post(
            "/mcp-bridge",
            headers=headers if credentials is None else credentials,
            json={"tool": tool, "arguments": arguments or {}},
        )
        assert reply.status_code == status, reply.text
        for sensitive in ("SECRET", "scope", VIEW, answer["token"], answer["share_id"]):
            assert sensitive not in reply.text
        return reply.json()

    return call, poll, headers


def test_diagnostics_require_new_explicit_consent_and_never_copy_raw_data(project):
    ui, body, db, _ = project
    graph = history.load(db, SCOPE, 1)
    entry = {
        "entity_id": A,
        "source": {"template": "SECRET/template.yml", "line": 555},
        "code": "UNRESOLVED_REFERENCE",
        "reason": "SECRET prompt",
        "message": "SECRET command",
        "path": "/SECRET",
        "file": "SECRET",
    }
    graph["diagnostics"] = [
        entry,
        entry,
        {**entry, "entity_id": "SECRET-outside", "scope": A},
        {**entry, "code": "UNRESOLVED_REFERENCE_SECRET"},
        {**entry, "code": "AWS_TARGET_FAILED"},
        {"code": "NETWORK_RULE_OWNER_UNRESOLVED", "scope": A},  # a category, not a node ID
        {"code": "CFN_DYNAMIC_AMBIGUOUS", "scope": B, "reason": "SECRET"},
        {"code": "TF_EXPRESSION_UNRESOLVED", "scope": "SECRET-outside"},
    ]
    graph["references"] = {
        "a": {"source_entity": A, "status": "unresolved", "path": "/SECRET"},
        "b": {"source_entity": B, "status": "ambiguous", "path": "/SECRET-other"},
        "c": {"source_entity": "SECRET-outside", "status": "ambiguous"},
    }
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE runs SET data=?", (history.encode(graph),))
    state = ui.get(DIAGRAM + "?mode=0").json()
    body["context"] = {k: state[k] for k in diagram_grant.Context.model_fields}
    previous, _, _ = share(project)
    assert all("diagnostics" not in node for node in previous("get_view")["nodes"])
    previous("get_view", {"include_diagnostics": True}, status=422)
    for injected in ({"diagnostics": [entry]}, {"include_diagnostics": "true"}):
        assert ui.post(MCP + "share", json={**body, **injected}).status_code == 422
    body["include_diagnostics"] = True
    call, poll, _ = share(project)
    view = call("get_view")
    first, second = view["nodes"]
    assert first["diagnostics"] == [
        {"category": "reference", "severity": "warning", "reason": "unresolved", "count": 2}
    ]
    assert sorted(second["diagnostics"], key=lambda row: row["category"]) == [
        {"category": "cloudformation", "severity": "warning", "reason": "ambiguous", "count": 1},
        {"category": "reference", "severity": "warning", "reason": "ambiguous", "count": 1},
    ]
    assert "diagnostics" not in call(
        "inspect_neighborhood", {"view_id": view["view_id"], "ids": [first["id"]]}
    )
    assert draft(call, view)["status"] == "pending"
    ui.post(MCP + "revoke", json={"share_id": poll["share_id"]}).raise_for_status()
    call("get_view", status=403)
    del body["include_diagnostics"]
    fresh, _, _ = share(project)
    assert all("diagnostics" not in node for node in fresh("get_view")["nodes"])


def test_diagnostics_response_is_bounded_at_the_selection_limit(project):
    from archscope.diagram_diagnostics import _TF_REASONS, RULES

    ui, body, db, _ = project
    graph = history.load(db, SCOPE, 1)
    ids = [f"SECRET-{i}" for i in range(200)]
    graph["nodes"] = {k: graph["nodes"][A] for k in ids}
    graph["edges"] = []
    graph["diagnostics"] = [
        {"code": code, "entity_id": k, "reason": "SECRET", "count": 2**53 - 1}
        for k in ids
        for code in RULES
    ] + [
        {"code": "TF_EXPRESSION_UNRESOLVED", "scope": k, "reason": reason}
        for k in ids
        for reason in _TF_REASONS
    ]
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE runs SET data=?", (history.encode(graph),))
    state = ui.get(DIAGRAM + "?mode=0").json()
    body.update(
        nodes=[{**NODES[0], "id": k} for k in ids],
        edges=[],
        context={k: state[k] for k in diagram_grant.Context.model_fields},
        include_diagnostics=True,
    )
    call, _, _ = share(project)
    view = call("get_view")
    assert len(view["nodes"]) == 200
    assert all(node["diagnostics"] for node in view["nodes"])
    assert len(diagram_mcp._encode(view)) < diagram_mcp._RESPONSE


def test_selected_diagnostics_only_count_active_conflicts_inside_the_share():
    from archscope.diagram_diagnostics import selected_diagnostics

    graph = {
        "nodes": {A: {}, B: {}, "C": {}, "outside": {}},
        "diagnostics": [
            {"code": "INVALID_RESOURCE", "entity_id": B, "severity": "SECRET"},
            {"code": "TF_EXPRESSION_UNRESOLVED", "scope": A, "reason": "cycle"},
            {"code": "TF_EXPRESSION_UNRESOLVED", "scope": A, "reason": "SECRET"},
            {"code": "CFN_STARTUP_UNRESOLVED", "scope": "outside"},
            {"code": "SOURCE_UNSUPPORTED", "repository": B},
            {"code": "NETWORK_RULE_LIMIT", "scope": B},
        ],
        "inferred": [
            {"from": A, "to": B, "conflict": "SECRET"},
            {"from": A, "to": "C", "conflict": "SECRET"},
            {"from": A, "to": "C", "conflict": "other"},
            {"from": A, "to": "outside", "conflict": "other"},
            {"from": A, "to": B, "conflict": "done", "conflict_resolved": True},
        ],
    }
    assert selected_diagnostics(graph, {"instance-0", "group-a", "external"}) == {}
    assert not any(r["category"] == "ai" for r in selected_diagnostics(graph, {A, B})[A])
    assert selected_diagnostics(graph, {A, B, "C"}) == {
        A: [
            {"category": "ai", "severity": "info", "reason": "conflict", "count": 1},
            {"category": "terraform", "severity": "info", "reason": "cycle", "count": 1},
            {"category": "terraform", "severity": "info", "reason": "unresolved", "count": 1},
        ],
        B: [
            {
                "category": "reference",
                "severity": "important",
                "reason": "missing_input",
                "count": 1,
            }
        ],
    }


def draft(call, view, dx=3):
    target = view["nodes"][0]["id"]
    return call(
        "preview_edits",
        {
            "view_id": view["view_id"],
            "ops": [{"kind": "move", "ids": [target], "dx": dx, "dy": 0}],
        },
    )


def measurement(poll, proposal, dx=3, **fields):
    nodes = [{k: n[k] for k in ("id", "x", "y", "width", "height")} for n in NODES]
    nodes[0]["x"] += dx
    return {
        **poll,
        "proposal_id": proposal["proposal_id"],
        "nodes": nodes,
        "overlaps": 0,
        "crossings": 1,
        **fields,
    }


def adoption(body, poll, proposal, x):
    return {
        **{k: body["context"][k] for k in diagram_store.View.model_fields},
        "version": 1,
        "action_id": str(uuid4()),
        "action": "apply",
        "grant": {**poll, "proposal_id": proposal["proposal_id"]},
        "intent": {"origin": "mcp", "level": 2, "targets": [A, B], "operations": proposal["ops"]},
        "edit": {
            "hidden": [],
            "muted": [],
            "added": [],
            "pins": {},
            "levels": {"2": {A: {"x": x, "y": 0}}},
        },
    }


def test_propose_adjust_submit_apply_and_restore(project):
    ui, body, db, _ = project
    call, poll, headers = share(project)
    view = call("get_view")
    a, b = [n["id"] for n in view["nodes"]]
    neighbors = call("inspect_neighborhood", {"view_id": view["view_id"], "ids": [a]})
    assert neighbors["edges"] == [{"source": a, "target": b, "status": "conditional"}]
    assert neighbors["omitted"] == 1
    first = draft(call, view)
    previous = {"proposal_id": first["proposal_id"], "view_id": view["view_id"]}
    assert call("get_preview", previous)["status"] == "pending"
    call("submit_proposal", previous, status=409)
    message = measurement(poll, first, blocked=1, reason="protected")
    ui.post(MCP + "render", json=message).raise_for_status()
    assert call("get_preview", previous)["blocked"] == 1
    assert call("get_preview", previous)["reason"] == "protected"
    call("submit_proposal", previous, status=409)
    revised = draft(call, view, 8)
    final = {"proposal_id": revised["proposal_id"], "view_id": view["view_id"]}
    assert ui.post(MCP + "render", json=message).status_code == 409
    call("submit_proposal", previous, status=409)
    ui.post(MCP + "render", json=measurement(poll, revised, 8)).raise_for_status()
    rendered = call("get_preview", final)
    assert rendered["nodes"][0]["x"] == 28 and rendered["crossings"] == 1
    assert call("submit_proposal", final)["status"] == "submitted"
    assert not ui.post(MCP + "poll", json=poll).json().get("agent_disconnected")
    call("disconnect")
    call("get_view", status=403)
    call("get_view", credentials={**headers, "X-Archscope-Client": "Y" * 43}, status=403)
    proposal = ui.post(MCP + "poll", json=poll).raise_for_status().json()
    assert proposal["status"] == "submitted"
    assert proposal["agent_disconnected"] is True
    assert proposal["ops"] == [{"kind": "move", "ids": [A], "dx": 8, "dy": 0}]
    with closing(sqlite3.connect(db)) as c:
        assert not c.execute("SELECT * FROM diagrams").fetchall()
        assert not c.execute("SELECT * FROM diagram_actions").fetchall()
    # Only the human-side API may adopt selected operations and restore the prior version.
    request = adoption(body, poll, proposal, 28)
    saved = ui.put(DIAGRAM, json=request).raise_for_status().json()
    assert ui.put(DIAGRAM, json=request).json() == saved
    assert ui.put(DIAGRAM, json={**request, "action_id": str(uuid4())}).status_code == 409
    with closing(sqlite3.connect(db)) as c:
        detail = c.execute("SELECT detail FROM diagram_actions").fetchone()[0]
    assert json.loads(detail)["intent"]["origin"] == "mcp"
    assert poll["share_id"] not in detail and poll["stamp"] not in detail
    assert ui.post(MCP + "poll", json=poll).status_code == 409
    state = ui.get(DIAGRAM + "?mode=0").json()
    assert state["edit"]["levels"]["2"][A]["x"] == 28
    request = {k: state[k] for k in diagram_store.View.model_fields}
    ui.put(
        DIAGRAM, json={**request, "version": 1, "action_id": str(uuid4()), "action": "restore"}
    ).raise_for_status()
    assert ui.get(DIAGRAM + "?mode=0").json()["edit"] is None


def test_commit_checks_order_scope_and_expiration_then_consumes_once(project):
    ui, body, db, _ = project
    call, poll, _ = share(project)
    view = call("get_view")
    args = {"view_id": view["view_id"]}
    move = {"kind": "move", "ids": [view["nodes"][0]["id"]], "dx": 3, "dy": 0}
    proposal = call("preview_edits", {**args, "ops": [move, {**move, "dx": 5}]})
    ui.post(MCP + "render", json=measurement(poll, proposal, 8)).raise_for_status()
    returned = ui.post(MCP + "poll", json=poll).json()
    full = returned["ops"]
    request = adoption(body, poll, returned, 25)

    def reject(*, grant=None, intent=None, status=409, **change):
        invalid = {**request, **change}
        if grant:
            invalid["grant"] = {**request["grant"], **grant}
        if intent:
            invalid["intent"] = {**request["intent"], **intent}
        assert ui.put(DIAGRAM, json=invalid).status_code == status

    reject()
    call("submit_proposal", {**args, "proposal_id": proposal["proposal_id"]})
    reject(grant={"share_id": "X" * 22})
    reject(grant={"stamp": "stale"})
    reject(grant={"proposal_id": "Y" * 22})
    reject(mode=1)
    reject(intent={"level": 3})
    reject(intent={"origin": "manual"}, status=422)
    assert ui.put(DIAGRAM, json={**request, "grant": None}).status_code == 422
    for operations in (list(reversed(full)), [full[0], full[0]], [{**full[1], "dy": 1}]):
        reject(intent={"operations": operations})
    for targets in ([A, "SECRET-outside"], [B], [A, A]):
        reject(intent={"targets": targets})
    request["intent"].update(operations=full[1:], targets=[A])
    with closing(sqlite3.connect(db)) as c, c:
        c.execute(
            "CREATE TRIGGER stop BEFORE INSERT ON diagram_actions BEGIN SELECT RAISE(ABORT,'rollback'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        ui.put(DIAGRAM, json=request)
    with closing(sqlite3.connect(db)) as c, c:
        assert not c.execute("SELECT * FROM diagrams").fetchall()
        c.execute("DROP TRIGGER stop")
    saved = ui.put(DIAGRAM, json=request).raise_for_status().json()
    assert saved["edit"]["levels"]["2"][A]["x"] == 25
    reject(action_id=str(uuid4()))
    call("get_view", status=403)
    # A late cleanup must never revoke a newly issued grant.
    body["context"] = {k: saved[k] for k in diagram_grant.Context.model_fields}
    body["nodes"] = [{**NODES[0], "fixed": True, "x": 25}, NODES[1]]
    fresh, *_ = share(project)
    for _ in range(2):
        ui.post(MCP + "revoke", json={"share_id": poll["share_id"]}).raise_for_status()
    assert fresh("get_view")["edges"] == 1
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE preferences SET content='{}'")
    fresh("get_view", status=409)


def test_discard_after_agent_disconnect_closes_the_share(project):
    ui, *_ = project
    call, poll, _ = share(project)
    view = call("get_view")
    proposal = draft(call, view)
    ui.post(MCP + "render", json=measurement(poll, proposal)).raise_for_status()
    call("submit_proposal", {"view_id": view["view_id"], "proposal_id": proposal["proposal_id"]})
    call("disconnect")
    response = ui.post(MCP + "discard", json={**poll, "proposal_id": proposal["proposal_id"]})
    assert response.status_code == 409
    assert ui.post(MCP + "poll", json=poll).status_code == 409


def test_late_render_and_old_alias_do_not_modify_a_new_share(project, caplog):
    ui, *_ = project
    old, ticket, _ = share(project)
    previous = old("get_view")
    proposal = draft(old, previous)
    delayed = measurement(ticket, proposal)
    old("disconnect")
    current, poll, _ = share(project)
    view = current("get_view")
    assert ui.post(MCP + "render", json=delayed).status_code == 409
    current(
        "inspect_neighborhood",
        {"view_id": view["view_id"], "ids": [previous["nodes"][0]["id"]]},
        status=422,
    )
    assert ui.post(MCP + "poll", json=poll).json()["status"] == "shared"
    assert draft(current, view)["status"] == "pending"
    assert "SECRET" not in caplog.text and ticket["share_id"] not in caplog.text


def test_expiry_during_saved_view_check_never_returns_stale_data(project, monkeypatch):
    ui, _, _, active = project
    now = [0.0]
    monkeypatch.setattr(diagram_grant, "monotonic", lambda: now[0])
    call, poll, _ = share(project)

    def delayed():
        now[0] += diagram_grant.HEARTBEAT + 1
        return True

    active.side_effect = delayed
    call("get_view", status=409)
    assert ui.post(MCP + "poll", json=poll).status_code == 409


def test_grant_expiring_before_commit_rolls_back_diagram_and_receipt(project, monkeypatch):
    from archscope import diagram_revision

    ui, body, db, _ = project
    now = [0.0]
    monkeypatch.setattr(diagram_grant, "monotonic", lambda: now[0])
    call, poll, _ = share(project)
    view = call("get_view")
    proposal = draft(call, view)
    ui.post(MCP + "render", json=measurement(poll, proposal)).raise_for_status()
    call("submit_proposal", {"view_id": view["view_id"], "proposal_id": proposal["proposal_id"]})
    submitted = ui.post(MCP + "poll", json=poll).json()
    request = adoption(body, poll, submitted, 23)
    save = diagram_revision.save

    def late(*args, **kwargs):
        result = save(*args, **kwargs)
        now[0] += diagram_grant.HEARTBEAT + 1
        return result

    monkeypatch.setattr(diagram_revision, "save", late)
    assert ui.put(DIAGRAM, json=request).status_code == 409
    with closing(sqlite3.connect(db)) as c:
        assert not c.execute("SELECT * FROM diagrams").fetchall()
        assert not c.execute("SELECT * FROM diagram_actions").fetchall()
    call("get_view", status=403)


@pytest.mark.parametrize(
    "change", ["revoke", "discard", "replaced", "expired", "setting", "generation", "annotation"]
)
def test_submitted_but_invalidated_proposal_cannot_be_saved(project, change, monkeypatch):
    ui, body, db, active = project
    call, poll, _ = share(project)
    view = call("get_view")
    proposal = draft(call, view)
    ui.post(MCP + "render", json=measurement(poll, proposal)).raise_for_status()
    call("submit_proposal", {"view_id": view["view_id"], "proposal_id": proposal["proposal_id"]})
    submitted = ui.post(MCP + "poll", json=poll).json()
    request = adoption(body, poll, submitted, 23)
    if change == "revoke":
        ui.post(MCP + "revoke", json={"share_id": poll["share_id"]}).raise_for_status()
    elif change == "discard":
        ui.post(
            MCP + "discard", json={**poll, "proposal_id": proposal["proposal_id"]}
        ).raise_for_status()
    elif change == "replaced":
        share(project)
    elif change == "expired":
        monkeypatch.setattr(diagram_grant, "monotonic", lambda: 1e12)
    elif change == "generation":
        active.return_value = False
    else:
        with closing(sqlite3.connect(db)) as c, c:
            if change == "setting":
                c.execute("UPDATE preferences SET content='{}'")
            else:
                c.execute("UPDATE annotations SET note='changed'")
    assert ui.put(DIAGRAM, json=request).status_code == 409
    with closing(sqlite3.connect(db)) as c:
        assert not c.execute("SELECT * FROM diagrams").fetchall()
        assert not c.execute("SELECT * FROM diagram_actions").fetchall()


def test_reject_wrong_scope_fixed_cards_extra_keys_and_competing_clients(project):
    ui, *_ = project
    call, poll, headers = share(project)
    view = call("get_view")
    call("get_view", credentials={}, status=403)
    call("get_view", credentials={**headers, "X-Archscope-Client": "Y" * 43}, status=403)
    a, b = [n["id"] for n in view["nodes"]]
    move = {"kind": "move", "ids": [a], "dx": 3, "dy": 0}
    for op in (
        {**move, "ids": [b]},
        {**move, "ids": [a, a]},
        {**move, "ids": ["SECRET-outside"]},
        {**move, "dx": 50000},
        {**move, "dx": "3"},
        {**move, "note": "SECRET"},
        {"kind": "save", "ids": [a]},
        {"kind": "unpin", "ids": [b]},
        {"kind": "group", "ids": [a], "name": "SECRET"},
    ):
        call("preview_edits", {"view_id": view["view_id"], "ops": [move, op]}, status=422)
    call("inspect_neighborhood", {"view_id": view["view_id"], "ids": [A]}, status=422)
    assert ui.post(MCP + "poll", json=poll).json()["status"] == "shared"
    proposal = draft(call, view)
    invalid = measurement(poll, proposal)
    invalid["nodes"][1]["x"] += 1
    assert ui.post(MCP + "render", json=invalid).status_code == 422
    assert ui.post(MCP + "poll", json=poll).json()["status"] == "pending"
    call("disconnect")
    assert ui.post(MCP + "poll", json=poll).status_code == 409


@pytest.mark.parametrize(
    "change", ["timeout", "stamp", "generation", "setting", "annotation", "revoke"]
)
def test_expiration_and_context_checks(project, change, monkeypatch):
    ui, _, db, active = project
    call, poll, _ = share(project)
    call("get_view")
    if change == "timeout":
        monkeypatch.setattr(diagram_grant, "monotonic", lambda: 1e12)
    elif change == "stamp":
        assert ui.post(MCP + "poll", json={**poll, "stamp": "changed"}).status_code == 409
    elif change == "generation":
        active.return_value = False
    elif change == "revoke":
        ui.post(MCP + "revoke", json={"share_id": poll["share_id"]}).raise_for_status()
    else:
        with closing(sqlite3.connect(db)) as c, c:
            if change == "setting":
                c.execute("UPDATE preferences SET content='{}'")
            else:
                c.execute("UPDATE annotations SET note='changed'")
    assert ui.post(MCP + "poll", json=poll).status_code == 409
    call("get_view", status=403)


def test_discard_keeps_grant_but_never_reuses_old_proposal(project):
    ui, *_ = project
    call, poll, _ = share(project)
    view = call("get_view")
    proposal = draft(call, view)
    ui.post(MCP + "render", json=measurement(poll, proposal)).raise_for_status()
    previous = {"view_id": view["view_id"], "proposal_id": proposal["proposal_id"]}
    call("submit_proposal", previous)
    answer = ui.post(MCP + "discard", json={**poll, "proposal_id": proposal["proposal_id"]})
    assert answer.json()["status"] == "shared"
    call("submit_proposal", previous, status=409)
    assert draft(call, view)["proposal_id"] != proposal["proposal_id"]
    other, *_ = share(project)
    assert other("get_view")["nodes"][0]["id"] != view["nodes"][0]["id"]
    call("get_view", status=403)


def test_share_only_selected_unaggregated_system_view(project):
    ui, body, db, _ = project
    for change in (
        {"level": 1},
        {"level": 3},
        {"level": 4},
        {"aggregated": True},
        {"nodes": []},
        {"nodes": [{**NODES[0], "id": "summary:1"}], "edges": []},
        {"context": {**body["context"], "mode": 1}},
        {"nodes": [{**NODES[0], "role": "SECRET"}]},
        {"edges": [{"source": A, "target": "SECRET", "status": "confirmed"}]},
    ):
        assert ui.post(MCP + "share", json={**body, **change}).status_code == 422
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE preferences SET content='{}'")
    assert ui.post(MCP + "share", json=body).status_code == 409


def test_share_resolves_saved_filter_instances_groups_and_pins(project):
    ui, body, db, _ = project
    graph = history.load(db, SCOPE, 1)
    graph["nodes"][A]["tf_instances"] = [{"id": "instance-0", "index": 0}]
    graph["nodes"]["SECRET-outside"]["repository"] = "other"
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE runs SET data=?", (history.encode(graph),))
    state = ui.get(DIAGRAM + "?mode=0&instances=true&repository=repo").json()

    def check(key, *, fixed=False, valid=False):
        context = {k: state[k] for k in diagram_grant.Context.model_fields}
        node = {**NODES[0], "id": key, "fixed": fixed}
        result = ui.post(
            MCP + "share", json={**body, "context": context, "edges": [], "nodes": [node]}
        )
        assert result.status_code == (200 if valid else 422)

    check(A)
    check("instance-0", valid=True)
    check("SECRET-outside")
    check("unregistered")
    edit = {
        "hidden": ["manual-aa"],
        "external": {"manual-aa": "SECRET", "manual-bb": "SECRET"},
        "muted": [],
        "added": [],
        "pins": {},
        "levels": {"2": {"manual-bb": {"x": 20, "y": 0}}},
        "groups": [
            {"id": "group-a", "members": ["instance-0", B], "closed": True, "name": "SECRET"}
        ],
    }
    update = {k: state[k] for k in diagram_store.View.model_fields}
    state = (
        ui.put(
            DIAGRAM,
            json={
                **update,
                "version": 1,
                "action": "manual",
                "action_id": str(uuid4()),
                "edit": edit,
            },
        )
        .raise_for_status()
        .json()
    )
    check("instance-0")
    check(B)
    check("group-a", valid=True)
    check("manual-aa")
    check("manual-bb")
    check("manual-bb", fixed=True, valid=True)


def test_stdio_handshake_and_eof_use_only_the_registered_loopback(project, monkeypatch):
    ui, *_ = project
    _, poll, headers = share(project)

    class Local:
        def __init__(self, host, port, timeout):
            assert host == "127.0.0.1" and port == 8765 and timeout <= 5

        def request(self, method, path, *, body, headers):
            assert method == "POST" and path == "/mcp-bridge"
            self.reply = ui.post(path, headers=headers, content=body)

        def getresponse(self):
            return Mock(status=self.reply.status_code, read=lambda _: self.reply.content)

        def close(self):
            pass

    monkeypatch.setattr("http.client.HTTPConnection", Local)
    reader, writer = io.BytesIO(), io.BytesIO()
    for n, (name, params) in enumerate(
        [
            ("initialize", {"protocolVersion": "2025-06-18"}),
            ("notifications/initialized", {}),
            ("tools/list", {}),
            ("tools/call", {"name": "get_view"}),
            ("tools/call", {"name": "save", "arguments": {"data": "SECRET"}}),
        ]
    ):
        rpc = {"jsonrpc": "2.0", "method": name, "params": params}
        if n != 1:
            rpc["id"] = n
        reader.write(json.dumps(rpc).encode() + b"\n")
    reader.write(b'{"id":1,"id":2}\n')
    reader.seek(0)
    transport = diagram_mcp.Loopback(8765, headers["Authorization"][7:])
    diagram_mcp.serve(reader, writer, transport)
    assert b"SECRET" not in writer.getvalue()
    handshake, tools, view, error, invalid = map(json.loads, writer.getvalue().splitlines())
    assert handshake["result"]["protocolVersion"] == "2025-06-18"
    assert [t["name"] for t in tools["result"]["tools"]] == list(diagram_grant.TOOLS)
    assert len(json.loads(view["result"]["content"][0]["text"])["nodes"]) == 2
    assert error["error"]["code"] == -32602 and invalid["error"]["code"] == -32700
    assert ui.post(MCP + "poll", json=poll).status_code == 409


def test_stdio_eof_after_lost_first_reply_detaches_the_client(project):
    ui, *_ = project
    call, poll, _ = share(project)

    def timeout(tool, arguments):
        response = call(tool, arguments)
        if tool == "get_view":
            raise TimeoutError("SECRET_TRANSPORT_DETAIL")
        return response

    reader = io.BytesIO(
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n'
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_view"}}\n'
    )
    writer = io.BytesIO()
    diagram_mcp.serve(reader, writer, timeout)
    assert json.loads(writer.getvalue().splitlines()[-1])["result"]["isError"]
    assert b"SECRET" not in writer.getvalue()
    assert ui.post(MCP + "poll", json=poll).status_code == 409


def test_disable_does_not_wait_for_heartbeat_or_affect_another_project(project):
    ui = project[0]
    call, _, _ = share(project)
    ui.app.state.bridge.disable("another")
    call("get_view")
    ui.app.state.bridge.disable(VIEW)
    call("get_view", status=403)
