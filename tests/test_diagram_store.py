"""Offline working-copy, compare-and-swap and replay checks for registered diagrams."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from archscope import diagram_store, history, layout_store

ROOT = "/api/diagrams"
DEFAULT = "/api/edits"
QUERY = "?mode=0&repository=web&instances=false&diagram=work"
EMPTY = {"pins": {}, "hidden": [], "muted": [], "added": []}
SCOPE = "registered:synthetic:example:2"
VIEW = "a" * 64
NODES = {
    "a": {"type": "AWS::S3::Bucket", "repository": "web", "stack_id": "orders"},
    "b": {"type": "AWS::Lambda::Function", "repository": "web", "stack_id": "orders"},
    "c": {"type": "AWS::Lambda::Function", "repository": "other"},
    "tf": {
        "type": "AWS::S3::Bucket",
        "repository": "web",
        "tf_instances": [{"id": "tf.0", "index": 0}],
    },
}


def insert(db, scope=SCOPE, partial=False):
    graph = {
        "metadata": {"repositories": ["web", "other"]},
        "nodes": NODES,
        "edges": [
            {
                "source_id": "b",
                "target_id": "a",
                "status": "conditional",
                "kind": "GET",
                "rule_id": "read",
            }
        ],
    }
    with closing(sqlite3.connect(db)) as c, c:
        return c.execute(
            "INSERT INTO runs(scope,stamp,count,partial,data) VALUES(?,1,4,?,?)",
            (scope, partial, history.encode(graph)),
        ).lastrowid


def browser(db, scope=SCOPE, view=VIEW, *, active=True):
    app = FastAPI()

    def begin(c):
        c.execute("BEGIN IMMEDIATE")
        if not active:
            raise HTTPException(409)

    layout_store.register(app, db, scope, view, begin)
    diagram_store.register(app, db, scope, view, begin)
    return TestClient(app)


@pytest.fixture
def db(tmp_path):
    database = tmp_path / "diagrams.sqlite"
    with closing(sqlite3.connect(database)) as c, c:
        c.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY,scope,stamp,count,partial,data)")
        c.execute("CREATE TABLE annotations(scope,node,kind,label,note)")
        c.execute("CREATE TABLE reviews(scope,digest,decision)")
    insert(database)
    return database


def read(client, run=1, query=QUERY):
    response = client.get(f"{ROOT}/{run}" + query)
    assert response.status_code == 200, response.text
    return response.json()


def default(client, revision=0):
    return client.put(
        DEFAULT,
        json={
            "version": 1,
            "view_key": VIEW,
            "mode": 0,
            "repository": "web",
            "instances": False,
            "edit": dict(EMPTY, hidden=["tf"]),
            "revision": revision,
        },
    )


def command(state, action="apply", target="a", offset=20):
    message = {
        k: state[k]
        for k in (
            "version",
            "view_key",
            "mode",
            "repository",
            "instances",
            "diagram",
            "revision",
            "context",
        )
    }
    message.update(action=action, action_id=str(uuid4()))
    if action != "restore":
        message["edit"] = {**(state["edit"] or EMPTY), "pins": {target: {"x": offset, "y": 50}}}
    if action == "apply":
        message["intent"] = {
            "level": 4,
            "targets": [target],
            "operations": [{"kind": "pin", "ids": [target]}],
        }
        if target in (state["edit"] or EMPTY)["pins"]:
            message["intent"]["operations"].insert(0, {"kind": "unpin", "ids": [target]})
    return message


def write(client, body, run=1):
    return client.put(f"{ROOT}/{run}", json=body)


def receipt(client, body):
    return client.get("/api/diagram-actions/" + body["action_id"])


def test_restart_preserves_batch_and_restores_only_the_working_copy(db):
    client = browser(db)
    insert(db)
    assert default(client).is_success
    original = read(client)
    assert original["latest_run"] == 2 and original["run_id"] == 1
    assert original["base_revision"] == 1 and original["revision"] == 0
    assert original["edit"]["hidden"] == ["tf"]
    body = command(original)
    body["intent"]["targets"].append("b")
    body["intent"]["operations"].insert(
        0, {"kind": "group", "ids": ["a", "b"], "name": "業務", "id": "group-1"}
    )
    body["edit"]["groups"] = [
        {"name": "業務", "members": ["a", "b"], "closed": False, "id": "group-1"}
    ]
    assert write(client, body).is_success
    restarted = browser(db)
    work = read(restarted)
    assert work["revision"] == 1 and work["can_restore"]
    assert work["edit"]["groups"] == body["edit"]["groups"]
    assert read(client, 2)["edit"] == original["edit"]
    assert read(client, 1, QUERY.replace("mode=0", "mode=1"))["edit"] is None
    assert read(client, 1, QUERY.replace("web", "other"))["edit"] is None
    assert read(client, 1, QUERY.replace("false", "true"))["edit"] is None
    undo = command(work, "restore")
    restored = write(restarted, undo).json()
    assert restored["edit"] == original["edit"] and not restored["can_restore"]
    assert restored["revision"] == 2
    assert write(client, command(restored, "restore")).status_code == 409
    assert client.get(DEFAULT + QUERY).json()["edit"] == original["edit"]
    assert write(client, undo).json() == restored
    with closing(sqlite3.connect(db)) as c:
        assert c.execute("SELECT revision FROM layouts").fetchall() == [(1,)]
        assert c.execute("SELECT COUNT(*) FROM diagrams").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM diagram_actions").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2


def test_response_loss_exact_replay_and_manual_follow_up(db):
    client = browser(db)
    body = command(read(client))
    assert receipt(client, body).status_code == 404
    result = write(client, body).json()
    assert result["revision"] == 1
    restarted = browser(db)
    assert receipt(restarted, body).json() == result
    assert write(restarted, body).json() == result
    stale = command(result, "restore")
    assert write(client, command(result, "manual", "b")).is_success
    assert write(client, stale).status_code == 409
    assert not read(restarted)["can_restore"]
    assert write(client, command(read(client), "restore")).status_code == 409
    assert write(client, body).json() == result
    assert read(client)["revision"] == 2
    body["edit"]["pins"]["a"]["x"] = 17
    assert write(client, body).status_code == 409
    assert receipt(browser(db, "other", "b" * 64), body).status_code == 404


@pytest.mark.parametrize("change", ["latest", "annotation", "review", "default", "selected"])
def test_input_change_rejects_stale_apply_and_restore(db, change):
    client = browser(db)
    first = write(client, command(read(client))).json()
    assert first["can_restore"]
    body = command(first, offset=40)
    if change == "latest":
        insert(db)
    elif change == "default":
        assert default(client).is_success
    else:
        with closing(sqlite3.connect(db)) as c, c:
            if change == "annotation":
                c.execute(
                    "INSERT INTO annotations VALUES(?, 'a','AWS::S3::Bucket','new','note')",
                    (SCOPE,),
                )
            if change == "review":
                c.execute("INSERT INTO reviews VALUES(?,'proposal','approved')", (SCOPE,))
            if change == "selected":
                c.execute("UPDATE runs SET partial=1 WHERE scope=?", (SCOPE,))
    assert write(client, body).status_code == 409
    assert receipt(client, body).status_code == 404
    current = read(client)
    assert current["revision"] == 1 and not current["can_restore"]
    assert write(client, command(current, "restore")).status_code == 409
    assert write(client, command(current, offset=40)).is_success


def test_concurrent_writers_and_duplicates(db):
    a, b = browser(db), browser(db)
    body = command(read(a))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(write, client, body) for client in (a, b)]
        first, second = [f.result() for f in futures]
        assert first.is_success and first.json() == second.json()
        work = read(a)
        futures = [
            pool.submit(write, client, command(work, offset=x)) for client, x in ((a, 21), (b, 22))
        ]
        assert sorted(f.result().status_code for f in futures) == [200, 409]
    assert read(a)["revision"] == 2


def test_unknown_run_generation_and_invalid_base_never_create_a_copy(db):
    client = browser(db)
    other = insert(db, scope="different")
    assert client.get(f"{ROOT}/{other}" + QUERY).status_code == 404
    base = read(client)
    assert write(browser(db, active=False), command(base)).status_code == 409
    assert write(client, dict(command(base), view_key="b" * 64)).status_code == 409
    assert write(client, dict(command(base), instances=True)).status_code == 409
    assert write(client, dict(command(base), mode=1)).status_code == 409
    assert write(client, command(base), insert(db)).status_code == 409
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("INSERT INTO layouts VALUES(?,0,'web',0,8,'invalid')", (SCOPE,))
    assert client.get(f"{ROOT}/1" + QUERY).status_code == 409
    assert write(client, command(base)).status_code == 409
    with closing(sqlite3.connect(db)) as c:
        assert c.execute("SELECT revision,content FROM layouts").fetchone() == (8, "invalid")
        assert c.execute("SELECT COUNT(*) FROM diagrams").fetchone()[0] == 0


def test_targets_are_local_and_unselected_changes_are_rejected(db):
    client = browser(db)
    base = read(client)
    for key in ("unknown", "c", "tf.0", "summary:x"):
        assert write(client, command(base, target=key)).status_code == 422
    body = command(base)
    body["edit"]["pins"]["b"] = {"x": 0, "y": 2}
    assert write(client, body).status_code == 422
    body = command(base)
    body["edit"]["hidden"] = ["a"]
    assert write(client, body).status_code == 422
    body = command(base)
    body["intent"]["operations"][0]["kind"] = "exec"
    assert write(client, body).status_code == 422
    body = command(base)
    body["intent"]["operations"][0]["ids"] = ["b"]
    assert write(client, body).status_code == 422
    expanded = read(client, 1, QUERY.replace("false", "true"))
    assert write(client, command(expanded, target="tf.0")).is_success
    assert read(client)["revision"] == 0


def test_empty_base_undo_and_action_rollback(db):
    client = browser(db)
    body = command(read(client))
    with closing(sqlite3.connect(db)) as c, c:
        c.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON diagram_actions BEGIN SELECT RAISE(ABORT,'failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        write(client, body)
    assert read(client)["revision"] == 0
    assert receipt(client, body).status_code == 404
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("DROP TRIGGER fail")
    assert write(client, body).is_success
    assert write(client, command(read(client), "restore")).is_success
    assert read(client)["edit"] is None


def test_saved_selection_guard_rejects_pinned_edits_and_stale_session(db):
    c = browser(db)
    start = read(c)
    assert diagram_store.current(db, SCOPE, VIEW, start)
    assert not diagram_store.current(db, SCOPE, VIEW, {**start, "mode": 3})
    assert not diagram_store.current(db, SCOPE, VIEW, {"mode": 0})
    pinned = write(c, command(start)).json()
    assert not diagram_store.current(db, SCOPE, VIEW, start)
    assert diagram_store.current(db, SCOPE, VIEW, pinned)
    body = command(pinned, offset=40)
    body["intent"]["operations"].pop(0)
    assert write(c, body).status_code == 422
    assert write(c, command(pinned, offset=40)).is_success
    assert not diagram_store.current(db, SCOPE, VIEW, pinned)


def test_nonzero_move_after_pinning_is_never_a_valid_intent(db):
    client = browser(db)
    start = read(client)
    move = {"kind": "move", "ids": ["a"], "dx": 10, "dy": 0}
    body = command(start)
    body["intent"]["operations"].append(move)
    assert write(client, body).status_code == 422
    pinned = write(client, command(start)).json()
    changed = command(pinned, offset=40)
    changed["intent"]["operations"].append(move)
    assert write(client, changed).status_code == 422
    unchanged = command(pinned)
    unchanged["intent"]["operations"] = [move]
    assert write(client, unchanged).status_code == 422
    assert read(client)["revision"] == 1


def test_group_expand_collapse_and_saved_relation_evidence(db):
    c = browser(db)
    body = command(read(c))
    group = {"id": "group-a", "name": "業務", "members": ["a", "b"], "closed": False}
    body["edit"] = {**EMPTY, "groups": [group]}
    body["intent"] = {
        "level": 2,
        "targets": ["a", "b"],
        "operations": [{"kind": "group", "id": "group-a", "ids": ["a", "b"], "name": " 業務 "}],
    }
    assert write(c, body).is_success
    assert write(c, command(read(c), target="group-a")).status_code == 422
    for action, ids in (("collapse", ["a", "b"]), ("expand", ["group-a"])):
        current = read(c)
        body = command(current)
        body["edit"] = {**EMPTY, "groups": [{**group, "closed": action == "collapse"}]}
        body["intent"] = {
            "level": 2,
            "targets": ids,
            "operations": [{"kind": action, "id": "group-a", "ids": ids}],
        }
        assert write(c, body).is_success
    with closing(sqlite3.connect(db)) as conn:
        detail = json.loads(
            conn.execute("SELECT detail FROM diagram_actions ORDER BY rowid LIMIT 1").fetchone()[0]
        )
    assert detail["intent"]["operations"][0]["kind"] == "group"
    assert detail["evidence"]["a"]["repository"] == "web"
    assert detail["evidence"]["a"]["stack_id"] == "orders"
    assert len(detail["evidence"]["a"]["relations"]) == 64
