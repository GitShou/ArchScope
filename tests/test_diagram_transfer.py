"""Named copies and conservative reassignment, entirely offline."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
import test_diagram_store as storage
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_diagram_store import (
    QUERY,
    ROOT,
    VIEW,
    browser,
    command,
    insert,
    read,
    receipt,
    write,
)

from archscope import diagram_grant, diagram_revision, diagram_store, diagram_transfer
from archscope.analysis import analyze_project

db = storage.db


def test_named_copy_requires_live_mcp_submission_and_replays_without_its_grant(db):
    # A single named diagram, one real in-memory grant, no socket or agent process.
    original = browser(db)
    state = save(original, copy(read(original)))
    app = FastAPI()
    bridge = diagram_grant.Bridge()
    diagram_store.register(
        app, db, storage.SCOPE, VIEW, lambda c: c.execute("BEGIN IMMEDIATE"), bridge=bridge
    )
    client = TestClient(app)
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("CREATE TABLE preferences(scope PRIMARY KEY,content)")
        c.execute("INSERT INTO preferences VALUES(?,?)", (storage.SCOPE, '{"mcp_enabled":true}'))
    rect = {"id": "a", "x": 20, "y": 50, "width": 200, "height": 87}
    share = diagram_grant.Share(
        context={k: state[k] for k in diagram_grant.Context.model_fields},
        level=2,
        aggregated=False,
        stamp="selected",
        nodes=[dict(rect, kind="data", fixed=False)],
        edges=[],
    )

    def current(context, **kwargs):
        return diagram_store.current(db, storage.SCOPE, VIEW, context.model_dump())

    owner = object()
    token = bridge.browser(owner, share, current)
    view = bridge.call(token["token"], "client", "get_view", {})
    agent_ids = [view["nodes"][0]["id"]]
    proposal = bridge.call(
        token["token"],
        "client",
        "preview_edits",
        {"view_id": view["view_id"], "ops": [{"kind": "pin", "ids": agent_ids}]},
    )
    grant = {
        "share_id": token["share_id"],
        "proposal_id": proposal["proposal_id"],
        "stamp": "selected",
    }
    bridge.browser(
        owner, diagram_grant.Render(**grant, nodes=[rect], overlaps=0, crossings=0), current
    )
    body = command(state)
    body["intent"].update(level=2, origin="mcp")
    body["edit"]["levels"] = {"2": body["edit"]["pins"]}
    body["edit"]["pins"] = {}
    assert write(client, body).status_code == 422
    body["grant"] = grant
    assert write(client, body).status_code == 409
    bridge.call(
        token["token"],
        "client",
        "submit_proposal",
        {"view_id": view["view_id"], "proposal_id": proposal["proposal_id"]},
    )
    assert write(client, dict(body, diagram="work")).status_code == 409
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE preferences SET content='{}'")
    assert write(client, body).status_code == 409
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("UPDATE preferences SET content=?", ('{"mcp_enabled":true}',))
    result = write(client, body)
    assert result.is_success and not bridge.grant
    assert result.json()["intents"][0]["origin"] == "mcp"
    assert write(client, body).json() == receipt(client, body).json() == result.json()
    assert write(client, dict(body, action_id=str(uuid4()))).status_code == 409
    assert not read(original)["edit"]


def test_p10_schema_keeps_intent_receipt_and_reversible_version(db):
    # An action originally committed without named-diagram fields or an origin.
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE diagrams(scope,run_id,mode,repository,instances,diagram,revision,content,previous,applied,"
            "PRIMARY KEY(scope,run_id,mode,repository,instances,diagram))"
        )
    client = browser(db)
    base = read(client)
    body = command(base)
    key = (storage.SCOPE, 1, 0, "web", False, "work")
    with closing(sqlite3.connect(db)) as conn, conn:
        assert "notes" in {r[1] for r in conn.execute("PRAGMA table_info(diagrams)")}
        source = diagram_revision.read(conn, key, VIEW).source
        validated = diagram_store.Update.model_validate(body)
        content = diagram_revision.encode(validated.edit)
        original = diagram_revision.digest_of([source, 1, content])
        request = validated.model_dump(exclude={"roles": True, "grant": True, "intent": {"origin"}})
        result = {
            "action_id": body["action_id"],
            "revision": 1,
            "context": original,
            "repository": "web",
            "mode": 0,
            "instances": False,
        }
        conn.execute(
            "INSERT INTO diagrams(scope,run_id,mode,repository,instances,diagram,revision,content,applied) VALUES(?,?,?,?,?,?,1,?,?)",
            (*key, content, original),
        )
        conn.execute(
            "INSERT INTO diagram_actions VALUES(?,?,?,?,?,?,?)",
            (
                storage.SCOPE,
                body["action_id"],
                1,
                "work",
                diagram_revision.digest_of([1, request]),
                json.dumps({"action": "apply", "intent": body["intent"]}),
                json.dumps(result),
            ),
        )
    reopened = browser(db)
    current = read(reopened)
    assert current["can_restore"]
    assert current["intents"][0]["origin"] == "manual"
    assert write(reopened, body).json() == result
    assert write(reopened, command(current, "restore")).is_success
    assert read(reopened)["edit"] is None and not read(reopened)["intents"]


def copy(source, name="移行説明"):
    return {
        "version": 1,
        "action_id": str(uuid4()),
        "view_key": VIEW,
        "mode": 0,
        "repository": "web",
        "instances": False,
        "name": name,
        "source": {k: source[k] for k in ("run_id", "diagram", "revision", "context")},
        "preview": True,
    }


def post(c, req, run=1):
    return c.post(f"{ROOT}/{run}", json=req)


def listed(c, run=1):
    return c.get(f"{ROOT}/{run}/list?mode=0&repository=web&instances=false").json()["diagrams"]


def save(c, req, run=1):
    preview = post(c, req, run)
    assert preview.is_success, preview.text
    body = dict(req, preview=False, target_context=preview.json()["target_context"])
    result = post(c, body, run)
    assert result.is_success, result.text
    assert receipt(c, body).json() == post(c, body, run).json() == result.json()
    return result.json()


def test_two_names_are_independent_and_restore_metadata(db):
    c = browser(db)
    work = write(c, command(read(c))).json()
    draft = copy(work)
    assert post(c, draft).is_success
    assert all(s["diagram"] == "work" for s in listed(c))
    assert receipt(c, draft).status_code == 404
    first = save(c, draft)
    assert first["diagram"].startswith("d-") and first["name"] == "移行説明"
    assert first["intents"][0]["operations"][0]["kind"] == "pin"
    roles = {**command(first, "roles"), "roles": {"a": "入口"}}
    roles.pop("edit")
    revised = write(c, roles).json()
    assert revised["roles"] == {"a": "入口"}
    second = save(c, copy(revised, "障害調査"))
    assert second["roles"] == revised["roles"]
    changed = write(c, command(second, offset=80)).json()
    assert changed["edit"]["pins"]["a"]["x"] == 80
    assert len(changed["intents"]) == 2
    c = browser(db)
    assert read(c)["roles"] == {}
    assert read(c, 1, QUERY.replace("work", first["diagram"])) == {
        k: v for k, v in revised.items() if k != "action_id"
    }
    status = write(c, command(changed, "restore")).json()
    assert status["edit"] == second["edit"] and status["intents"] == first["intents"]
    assert len(listed(c)) == 3
    assert post(c, copy(revised)).status_code == 409
    assert c.get(ROOT + "/1" + QUERY.replace("work", "d-" + str(uuid4()))).status_code == 404


def test_copy_requires_live_source_and_verified_target_and_no_mutation_in_preview(db):
    c = browser(db)
    insert(db)
    current = read(c)
    request = copy(current)
    preview = post(c, request, 2).json()
    assert not listed(c, 2)
    assert post(c, dict(request, preview=False), 2).status_code == 422
    final = dict(request, preview=False, target_context=preview["target_context"])
    assert post(c, dict(final, name="改変"), 2).status_code == 409
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE runs SET partial=1 WHERE id=2")
    assert post(c, final, 2).status_code == 409
    assert write(c, command(current)).is_success
    assert post(c, request, 2).status_code == 409
    assert receipt(c, request).status_code == 404
    assert post(c, copy(read(c, 2)), 1).status_code == 409


def test_partial_run_has_no_reapplied_edits_and_original_survives(db):
    c = browser(db)
    work = write(c, command(read(c))).json()
    insert(db)
    same = save(c, copy(read(c)), 2)
    assert same["edit"]["pins"] == work["edit"]["pins"]
    assert any(r["status"] == "applied" for r in same["changes"])
    insert(db, partial=True)
    held = save(c, copy(read(c)), 3)
    assert not held["edit"]["pins"] and not held["intents"]
    assert any(r["status"] == "partial" for r in held["changes"])
    assert read(c)["edit"] == work["edit"]


def graph(nodes, edges=None):
    return {
        "nodes": {
            k: {"type": kind, "logical_id": k, "repository": "web", "stack_id": "prod"}
            for k, kind in nodes.items()
        },
        "metadata": {},
        "edges": edges or [],
    }


def test_ambiguous_operations_and_related_groups_held_but_unrelated_pin_kept():
    before = graph({"a": "T", "b": "T", "c": "X", "d": "Y", "e": "Z"})
    after = graph({"a": "T", "b": "T", "c": "X", "d": "Y", "e": "Z", "new": "Added"})
    after["edges"].append(
        {"source_id": "a", "target_id": "b", "kind": "use", "status": "conditional"}
    )
    data = {
        "pins": {k: {"x": 1, "y": 2} for k in ("a", "c", "d", "e")},
        "groups": [{"id": "group-1", "name": "業務", "members": ["b", "c"], "closed": True}],
    }
    notes = {
        "roles": {"e": "再利用", "d": "要確認"},
        "intents": [
            {
                "level": 4,
                "targets": ["c", "d"],
                "operations": [{"kind": "align", "axis": "x", "ids": ["c", "d"]}],
            }
        ],
    }
    result, meta = diagram_transfer.transfer(before, after, data, notes)
    assert set(result["pins"]) == {"e"} and not result["groups"] and not meta["intents"]
    assert meta["roles"] == {"e": "再利用"}
    assert {r["status"] for r in meta["changes"]} == {"added", "changed", "held", "applied"}


@pytest.mark.parametrize(
    "old,new,status",
    [
        ("a", "b", "renamed"),
        ("a", "bc", "split"),
        ("ab", "c", "merged"),
        ("ab", "cd", "ambiguous"),
        ("a", "", "removed"),
    ],
)
def test_no_guess_based_on_name_and_kind(old, new, status):
    _, meta = diagram_transfer.transfer(
        graph(dict.fromkeys(old, "AWS::S3::Bucket")),
        graph(dict.fromkeys(new, "AWS::S3::Bucket")),
        {},
        {"roles": {"a": "入口"}},
    )
    assert not meta["roles"]
    assert all(item["status"] == status for item in meta["changes"] if item["id"] in old)


def test_same_id_but_owner_or_type_or_name_changed_is_held():
    old = graph(dict.fromkeys("abc", "AWS::S3::Bucket"))
    new = graph(dict.fromkeys("abc", "AWS::S3::Bucket"))
    new["nodes"]["a"]["type"] = "other"
    new["nodes"]["b"]["stack_id"] = "stage"
    new["nodes"]["c"]["logical_id"] = "renamed"
    _, meta = diagram_transfer.transfer(old, new, {}, {"roles": dict.fromkeys("abc", "入口")})
    assert not meta["roles"]
    assert {r["id"]: r["status"] for r in meta["changes"]} == {
        "a": "changed",
        "b": "changed",
        "c": "renamed",
    }


@pytest.mark.parametrize("link", ["reference", "traffic", "scaling"])
def test_physical_forwarding_holds_old_and_new_targets_and_origin_only(link):
    def scenario(target):
        kind = "AWS::AutoScaling::AutoScalingGroup" if link == "scaling" else "AWS::EC2::Instance"
        data = graph(
            {
                "lb": "AWS::ElasticLoadBalancingV2::LoadBalancer",
                "listener": "AWS::ElasticLoadBalancingV2::Listener",
                "tg": "AWS::ElasticLoadBalancingV2::TargetGroup",
                "a": kind,
                "b": kind,
                "unrelated": kind,
            }
        )

        def traffic(a, b):
            data["edges"].append(
                {"source_id": a, "target_id": b, "kind": "TRAFFIC", "status": "confirmed"}
            )

        traffic("lb", "listener")
        traffic("listener", "tg")
        if link == "traffic":
            traffic("tg", target)
        elif link == "scaling":
            data["references"] = {
                "r": {
                    "source_entity": target,
                    "resolved_target_ids": ["tg"],
                    "status": "resolved",
                    "path": "/Properties/TargetGroupARNs/0",
                }
            }
        else:
            data["references"] = {
                "r": {
                    "source_entity": "tg",
                    "resolved_target_ids": [target],
                    "status": "resolved",
                    "path": "/Properties/Targets/0/Id",
                }
            }
        return data

    pins = {k: {"x": i, "y": 0} for i, k in enumerate(("lb", "a", "b", "unrelated"))}
    edit, notes = diagram_transfer.transfer(
        scenario("a"), scenario("b"), {"pins": pins}, {"roles": {"a": "入口"}}
    )
    assert set(edit["pins"]) == {"unrelated"} and not notes["roles"]
    assert {x["id"] for x in notes["changes"] if x["status"] == "changed"} >= {"a", "b", "lb"}


def test_nontraffic_references_are_evidence_but_not_forwarding():
    def scenario(target):
        data = graph(
            {
                "lb": "AWS::ElasticLoadBalancingV2::LoadBalancer",
                "tg": "AWS::ElasticLoadBalancingV2::TargetGroup",
                "a": "AWS::EC2::Instance",
                "b": "AWS::EC2::Instance",
            },
            [{"source_id": "lb", "target_id": "tg", "kind": "TRAFFIC", "status": "confirmed"}],
        )
        data["references"] = {
            "r": {
                "source_entity": "tg",
                "resolved_target_ids": [target],
                "status": "resolved",
                "path": "/Properties/SecurityGroups/0",
            }
        }
        return data

    _, notes = diagram_transfer.transfer(
        scenario("a"), scenario("b"), {}, {"roles": {"a": "対象", "lb": "入口"}}
    )
    assert notes["roles"] == {"lb": "入口"}


def test_instance_ids_survive_reordering_and_unrelated_tf_pair_additions():
    def repeated(letters):
        data = graph({"left": "AWS::EC2::Instance", "right": "AWS::EC2::Subnet"})
        for key, node in data["nodes"].items():
            node["tf_instances"] = [{"id": key + v, "index": i} for i, v in enumerate(letters)]
        data["edges"] = [
            {
                "source_id": "left",
                "target_id": "right",
                "kind": "DEPENDENCY",
                "status": "confirmed",
                "tf_pairs": [{"from": "left" + v, "to": "right" + v} for v in letters],
            }
        ]
        return data

    data = {"pins": {"leftb": {"x": 1, "y": 2}}}
    for letters in ("abc", "bcd"):
        out, _ = diagram_transfer.transfer(
            repeated("bc"), repeated(letters), data, {}, instances=True
        )
        assert out["pins"] == data["pins"]
    changed = repeated("bc")
    changed["edges"][0]["tf_pairs"][0]["to"] = "rightc"
    out, _ = diagram_transfer.transfer(repeated("bc"), changed, data, {}, instances=True)
    assert not out["pins"]


def test_physical_forwarding_from_real_template_rejects_removed_target(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr("boto3.Session", lambda *a, **kw: pytest.fail("AWS"))
    content = (Path(__file__).parents[1] / "examples/priority-s/template.yaml").read_text(
        encoding="utf8"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    template = repo / "template.yaml"
    template.write_text(content, encoding="utf8")
    before = analyze_project(repo, None)
    template.write_text(
        content.replace("Targets: [{Id: !Ref Worker}]", "Targets: []"), encoding="utf8"
    )
    after = analyze_project(repo, None)
    resources = {node["logical_id"]: key for key, node in before["nodes"].items()}
    lb = resources["LoadBalancer"]
    _, notes = diagram_transfer.transfer(before, after, {}, {"roles": {lb: "入口"}})
    assert not notes["roles"]
    assert any(item["id"] == lb and item["status"] == "changed" for item in notes["changes"])


def test_relay_cycle_holds_affected_paths_without_blocking_other_components():
    original = graph(
        {
            "root": "AWS::ApiGatewayV2::Api",
            "route": "AWS::ApiGatewayV2::Route",
            "integration": "AWS::ApiGatewayV2::Integration",
            "independent": "AWS::S3::Bucket",
        }
    )
    for a, b in (("root", "route"), ("route", "integration"), ("integration", "route")):
        original["edges"].append(
            {"source_id": a, "target_id": b, "kind": "TRAFFIC", "status": "confirmed"}
        )
    _, notes = diagram_transfer.transfer(
        original, original, {}, {"roles": {"root": "入口", "independent": "保管"}}
    )
    assert notes["roles"] == {"independent": "保管"}
    assert any(r["id"] == "root" and r["status"] == "held" for r in notes["changes"])


def test_traffic_destination_type_change_also_holds_source_even_when_id_stays_the_same():
    def network(destination):
        return graph(
            {
                "lb": "AWS::ElasticLoadBalancingV2::LoadBalancer",
                "tg": "AWS::ElasticLoadBalancingV2::TargetGroup",
                "target": destination,
            },
            [
                {"source_id": source, "target_id": target, "kind": "TRAFFIC", "status": "confirmed"}
                for source, target in (("lb", "tg"), ("tg", "target"))
            ],
        )

    _, notes = diagram_transfer.transfer(
        network("AWS::Lambda::Function"), network("AWS::IAM::Role"), {}, {"roles": {"lb": "入口"}}
    )
    assert not notes["roles"]
