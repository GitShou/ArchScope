"""Offline boundaries between immutable runs, reviews, defaults and saved diagrams."""

import json
import sqlite3
from contextlib import closing
from unittest.mock import Mock

import pytest
import test_diagram_store as storage
from test_diagram_store import (
    QUERY,
    ROOT,
    SCOPE,
    VIEW,
    browser,
    command,
    default,
    insert,
    read,
    write,
)
from test_diagram_transfer import copy, post, save

from archscope import diagram_store, history, layout_store

db = storage.db


@pytest.mark.parametrize("retained", ["default", "nothing", "role", "other_level"])
def test_anchors_follow_retained_edits_across_approval(db, retained):
    insert(db)
    graph = history.load(db, SCOPE, 1)
    item = {"from": "a", "to": "tf", "operation": "GET"}
    graph["inferred"] = [item]
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE runs SET data=?", (history.encode(graph),))
    client = browser(db)
    query = QUERY
    if retained == "default":
        base = command(read(client))
        for k in ("diagram", "action_id", "intent", "action", "context"):
            base.pop(k)
        assert client.put(storage.DEFAULT, json=base).is_success
        new = save(client, copy(read(client)))
        query = QUERY.replace("diagram=work", "diagram=" + new["diagram"])
    else:
        first = command(read(client))
        if retained == "other_level":
            first["action"] = "manual"
            first.pop("intent")
            first["edit"]["levels"] = {"1": dict(first["edit"]["pins"])}
        pinned = write(client, first).json()
        if retained == "role":
            role = command(pinned, "roles")
            role.pop("edit")
            role["roles"] = {"a": "入口"}
            pinned = write(client, role).json()
        unpin = command(pinned)
        unpin["intent"]["operations"].pop()
        unpin["edit"]["pins"] = {}
        assert write(client, unpin).is_success
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("INSERT INTO reviews VALUES(?,?,'approved')", (SCOPE, history.fingerprint(item)))
    if retained != "default":
        assert write(client, command(read(client), offset=90)).is_success
    result = post(client, copy(read(client, query=query)), 2).json()
    expected = "applied" if retained == "nothing" else "changed"
    assert next(r["status"] for r in result["changes"] if r["id"] == "a") == expected
    assert ("a" in result["edit"]["pins"]) == (retained == "nothing")


@pytest.mark.parametrize(
    "initial,later",
    [("apply", "apply"), ("apply", "manual"), ("manual", "apply"), ("apply", "roles")],
)
def test_second_selection_does_not_replace_evidence_of_an_earlier_action(db, initial, later):
    insert(db)
    graph = history.load(db, SCOPE, 1)
    item = {"from": "a", "to": "tf", "operation": "GET"}
    graph["inferred"] = [item]
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE runs SET data=?", (history.encode(graph),))
    client = browser(db)
    first = write(client, command(read(client), initial)).json()
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("INSERT INTO reviews VALUES(?,?,'approved')", (SCOPE, history.fingerprint(item)))
        c.execute(
            "INSERT INTO annotations VALUES(?,'a','AWS::S3::Bucket','利用者補足','保存済みメモ')",
            (SCOPE,),
        )
    # Changing B or a role name must not certify A's older placement.
    body = command(read(client), later, target="b")
    if later == "roles":
        body.pop("edit")
        body["roles"] = {"a": "入口"}
    else:
        body["edit"]["pins"].update(first["edit"]["pins"])
        if later == "apply":
            body["intent"]["targets"].append("a")
    assert write(client, body).is_success
    result = post(client, copy(read(client)), 2).json()
    assert set(result["edit"]["pins"]) == ({"b"} if later != "roles" else set())
    assert next(r["status"] for r in result["changes"] if r["id"] == "a") == "changed"
    current = history.load(db, SCOPE, 1, details=True)
    assert current["inferred"][0]["decision"] == "approved"
    assert current["nodes"]["a"]["annotation"]["note"] == "保存済みメモ"
    assert "annotation" not in history.load(db, SCOPE, 1)["nodes"]["a"]


def test_unversioned_notes_kept_until_explicit_write(db):
    client = browser(db)
    first = write(client, command(read(client))).json()
    with closing(sqlite3.connect(db)) as conn, conn:
        notes = json.loads(conn.execute("SELECT notes FROM diagrams").fetchone()[0])
        notes.pop("version", None)
        legacy = json.dumps(notes)
        conn.execute("UPDATE diagrams SET notes=?", (legacy,))
    reopened = read(browser(db))
    assert reopened["intents"] == first["intents"]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT notes FROM diagrams").fetchone()[0] == legacy
    assert write(client, command(reopened, offset=55)).is_success
    assert write(client, command(read(client), "restore")).json()["intents"] == first["intents"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"version": 3},
        {"version": True},
        {"roles": {"a": {"unexpected": True}}},
        {"intents": [{"operations": [{"kind": "unknown"}]}]},
        {"changes": [{"status": "unknown"}]},
    ],
)
def test_bad_or_newer_notes_are_never_exposed_or_rewritten(db, overrides):
    client = browser(db)
    assert write(client, command(read(client))).is_success
    with closing(sqlite3.connect(db)) as c, c:
        info = json.loads(c.execute("SELECT notes FROM diagrams").fetchone()[0])
        raw = json.dumps({**info, **overrides})
        c.execute("UPDATE diagrams SET notes=?", (raw,))
    assert client.get(ROOT + "/1" + QUERY).status_code == 409
    with closing(sqlite3.connect(db)) as c:
        assert c.execute("SELECT notes,revision FROM diagrams").fetchone() == (raw, 1)


def test_corrupt_previous_notes_block_an_undo_as_a_unit(db):
    client = browser(db)
    work = write(client, command(read(client))).json()
    with closing(sqlite3.connect(db)) as c, c:
        old = json.loads(c.execute("SELECT previous_notes FROM diagrams").fetchone()[0])
        c.execute("UPDATE diagrams SET previous_notes=?", (json.dumps({**old, "version": 55}),))
    assert write(client, command(work, "restore")).status_code == 409
    assert read(client)["edit"] == work["edit"]
    with closing(sqlite3.connect(db)) as c:
        assert c.execute("SELECT COUNT(*) FROM diagram_actions").fetchone() == (1,)


def test_matching_revision_alone_cannot_replace_an_unknown_default_format(db):
    c = browser(db)
    assert default(c).is_success
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE layouts SET content=?", ('{"version":5}',))
    assert default(c, revision=1).status_code == 409
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT revision,content FROM layouts").fetchone() == (
            1,
            '{"version":5}',
        )


def test_current_checks_version_and_digest_without_loading_a_layout(db, monkeypatch):
    c = browser(db)
    assert default(c).is_success
    state = write(c, command(read(c))).json()
    counter = Mock(wraps=layout_store.Edit.model_validate)
    monkeypatch.setattr(layout_store.Edit, "model_validate", counter)
    assert diagram_store.current(db, SCOPE, VIEW, state)
    assert counter.call_count == 0
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE runs SET data=replace(data,'orders','orders2')")
    assert not diagram_store.current(db, SCOPE, VIEW, state)


def test_transfer_reads_graphs_from_one_snapshot_without_preparing_history_diffs(db, monkeypatch):
    insert(db)
    c = browser(db)
    work = write(c, command(read(c))).json()
    connect = Mock(wraps=sqlite3.connect)
    diff = Mock(wraps=history._application_details)
    monkeypatch.setattr(sqlite3, "connect", connect)
    monkeypatch.setattr(history, "_application_details", diff)
    assert post(c, copy(work), 2).is_success
    assert (connect.call_count, diff.call_count) == (1, 0)


def test_invalid_previous_history_version_cannot_create_a_removal(db):
    insert(db)
    graph = history.load(db, SCOPE, 2)
    graph["application"] = {"flows": [], "repositories": [{"languages": ["TypeScript"]}]}
    old = {
        **graph,
        "metadata": {"schema_version": True},
        "edges": [dict(graph["edges"][0], kind="APP_CALL")],
    }
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE runs SET data=? WHERE id=1", (json.dumps(old),))
        c.execute("UPDATE runs SET data=? WHERE id=2", (history.encode(graph),))
    assert "changes" not in history.load(db, SCOPE, 2, details=True)["application"]
