"""Static-only fixtures. The code in the temporary projects must never be imported."""

import copy
import json

import pytest

from archscope.analysis import analyze_project
from archscope.assist import prepare
from archscope.investigation_sources import discover_sources, inspect_related

CF = """Resources:
  Store: {Type: AWS::DynamoDB::Table}
  Fn:
    Type: AWS::Lambda::Function
    Properties:
      Handler: task.handler
      Runtime: python3.12
      Environment:
        Variables:
          TABLE_A: !Ref Store
"""
ENTRY = """from store import Writer as Receiver
def handler(event, context):
    client = Receiver()
    return client.submit(event)
"""
STORE = """raise AssertionError("UNEXECUTED")
class Writer:
    def submit(self, event):
        return self.save(event)
    def save(self, event):
        return remote.put_item(TableName=table, Item=event)
    def unrelated(self):
        return remote.get_item(TableName='PRIVATE_LITERAL')
"""


def project(root, entry=ENTRY, helper=STORE, template=CF):
    for file, text in (("task.py", entry), ("store.py", helper), ("infra.yaml", template)):
        (root / file).write_text(text, encoding="utf8")
    graph = analyze_project(root, None, preview=True)
    old = copy.deepcopy(graph)
    rows = discover_sources(graph, root)
    assert graph == old
    return graph, [r for r in rows if not r.get("review_edge")]


def test_import_method_and_sibling_call(tmp_path):
    graph, rows = project(tmp_path)
    (row,) = rows
    assert row["file"] == "store.py" and row["line"] == 6
    assert row["reference"] in graph["references"]
    assert {s["file"] for s in row["sites"]} == {"infra.yaml", "task.py", "store.py"}
    assert {"import", "handler", "method", "class", "sdk", "binding"} <= {
        s["kind"] for s in row["sites"]
    }
    shape = inspect_related(tmp_path, row)
    assert (shape["files"], shape["functions"], shape["methods"]) == (3, 3, 2)
    assert shape["operation"] == "PutItem" and shape["explicit_destination"]
    assert "PRIVATE_LITERAL" not in json.dumps(rows)
    shown = json.dumps([prepare(rows), shape])
    assert not any(
        t in shown
        for t in (
            "store.py",
            "infra.yaml",
            "Receiver",
            "Writer",
            "TABLE_A",
            "Store",
            "UNEXECUTED",
            "PRIVATE_LITERAL",
        )
    )


@pytest.mark.parametrize("file", ["store.py", "task.py", "infra.yaml"])
def test_change_of_any_dependency_rejects_the_candidate(tmp_path, file):
    _, rows = project(tmp_path)
    (tmp_path / file).write_text("changed")
    with pytest.raises(ValueError):
        inspect_related(tmp_path, rows[0])


def test_direct_local_function_and_import_alias(tmp_path):
    _, rows = project(
        tmp_path,
        """import store as alias
def handler(event, context):
    return send(event)
def send(event):
    return alias.submit(event)
""",
        """def submit(event):
    return db.put_item(Item=event)
""",
    )
    assert [s["kind"] for s in rows[0]["sites"]].count("function") == 2
    assert not inspect_related(tmp_path, rows[0])["explicit_destination"]


@pytest.mark.parametrize(
    "entry,helper",
    [
        (ENTRY.replace("event, context", "event, Receiver"), STORE),
        (ENTRY, STORE + "\nclass Writer: pass"),
        (ENTRY, STORE.replace("    def save", "    @decorated\n    def save")),
        ("def handler(event, context):\n    return handler(event, context)", STORE),
        (ENTRY, STORE.replace("TableName=table", "TableName='unrelated'")),
    ],
)
def test_ambiguous_unsupported_or_recursive_import_is_not_guessed(tmp_path, entry, helper):
    _, rows = project(tmp_path, entry, helper)
    assert not rows


def test_existing_candidates_and_confirmed_calls_are_not_duplicated(tmp_path):
    graph, rows = project(tmp_path, "def handler(e,c):\n    client.put_item(Item=e)")
    assert graph["candidates"] and not rows
    graph, rows = project(
        tmp_path,
        """import boto3, os
def handler(e,c):
    client=boto3.client("dynamodb")
    client.put_item(TableName=os.environ["TABLE_A"],Item=e)
""",
    )
    assert graph["code_operations"] and not rows


def test_distinct_explicit_conditional_destinations_only(tmp_path):
    template = (
        CF.replace("  Fn:", "  Backup: {Type: AWS::DynamoDB::Table}\n  Fn:")
        + "          TABLE_B: !Ref Backup\n"
    )
    assert not project(tmp_path, template=template)[1]
    helper = "import os\n" + STORE.replace(
        "TableName=table", "TableName=os.environ['TABLE_A'] if active else os.getenv('TABLE_B')"
    )
    _, rows = project(tmp_path, helper=helper, template=template)
    assert len(rows) == 2
    assert {r["to"].split("#")[-1] for r in rows} == {"Store", "Backup"}
    assert len({r["reference"] for r in rows}) == 2
    assert all(inspect_related(tmp_path, r)["conditional"] for r in rows)
    assert not project(tmp_path, helper=helper.replace("TABLE_B", "MISSING"), template=template)[1]


def test_cross_repository_review_rechecks_both_sides(tmp_path):
    source = tmp_path / "external-code"
    infra = tmp_path / "stack"
    source.mkdir()
    infra.mkdir()
    (source / "task.py").write_text(ENTRY)
    (source / "store.py").write_text(STORE)
    (infra / "infra.yaml").write_text(CF)
    config = tmp_path / "project.json"
    config.write_text(
        json.dumps(
            {
                "repositories": [
                    {"id": "app", "path": "external-code"},
                    {"id": "iac", "path": "stack"},
                ]
            }
        )
    )
    roots = {}
    graph = analyze_project(tmp_path, config, preview=True, source_map=roots)
    rows = discover_sources(graph, roots)
    (deployment,) = [r for r in rows if r["operation"] == "AppDeployment"]
    (op,) = [r for r in rows if r["operation"] == "PutItem"]
    assert deployment["review_edge"] in {e["id"] for e in graph["edges"]}
    assert {s["file"] for s in deployment["sites"]} == {"app/task.py", "iac/infra.yaml"}
    assert inspect_related(roots, deployment)["cross_repository"]
    assert inspect_related(roots, op)["cross_repository"]
    assert not discover_sources(graph, {"app": source})
    (infra / "infra.yaml").write_text(CF + "\n")
    for row in rows:
        with pytest.raises(ValueError):
            inspect_related(roots, row)


@pytest.mark.parametrize(
    "unsafe",
    [
        "../task.py",
        "bad/../task.py",
        "C:/task.py",
        "bad\\task.py",
        "//host/file.py",
        ".aws/file.py",
        "file.py:stream",
        "./task.py",
    ],
)
def test_out_of_scope_paths_and_tampering(tmp_path, unsafe):
    graph, rows = project(tmp_path)
    handler = next(e for e in graph["edges"] if e.get("rule_id") == "app.handler")
    handler["evidence_sites"][0]["template"] = unsafe
    graph["nodes"][handler["source_id"]]["source"]["template"] = unsafe
    assert not discover_sources(graph, tmp_path)
    rows[0]["sites"][1]["file"] = unsafe
    with pytest.raises(ValueError):
        inspect_related(tmp_path, rows[0])


def test_oversize_and_linked_module_do_not_generate_rows(tmp_path, monkeypatch):
    _, rows = project(tmp_path, helper=STORE + "#" * 2**20)
    assert not rows
    original = type(tmp_path).is_symlink
    monkeypatch.setattr(type(tmp_path), "is_symlink", lambda p: p.name == "store.py" or original(p))
    assert not project(tmp_path)[1]


@pytest.mark.parametrize(
    "line",
    [
        "raise RuntimeError()\n    db.put_item(Item=e)",
        "db.put_item(TableName='other'+'table')",
        "db.put_item(TableName=f'table-{e}')",
        "table='different_table'\n    db.put_item(TableName=table)",
        "db.put_item(**{'TableName': 'other'})",
        "os=e['lookup']\n    db.put_item(TableName=os.getenv('TABLE_A'))",
    ],
)
def test_excludes_unreachable_calls_and_wrong_explicit_targets(tmp_path, line):
    entry = "from store import save\ndef handler(e,c): return save(e)"
    helper = "import os\ndef save(e):\n    " + line
    assert not project(tmp_path, entry, helper)[1]


def test_new_import_collision_and_changed_branch_metadata_invalidate_trace(tmp_path):
    _, rows = project(tmp_path)
    with pytest.raises(ValueError):
        inspect_related(tmp_path, dict(rows[0], conditional=True))
    (tmp_path / "store").mkdir()
    (tmp_path / "store/__init__.py").write_text("")
    with pytest.raises(ValueError):
        inspect_related(tmp_path, rows[0])


def test_one_file_with_two_calls_on_same_line_keeps_distinct_columns(tmp_path):
    _, rows = project(
        tmp_path,
        "from store import save\ndef handler(e,c): return save(e)",
        "def save(e): db.put_item(Item=e); db.put_item(Item=e)",
    )
    assert len({r["column"] for r in rows}) == 2


def test_existing_application_edges_and_intermediate_evidence(tmp_path):
    (tmp_path / "main.yaml").write_text("""Resources:
  DB: {Type: AWS::RDS::DBCluster}
  Fn:
    Type: AWS::Lambda::Function
    Properties:
      Handler: task.handler
      Environment: {Variables: {DB_HOST: !GetAtt DB.Endpoint.Address}}
  LB: {Type: AWS::ElasticLoadBalancingV2::LoadBalancer}
  Host:
    Type: AWS::Route53::RecordSet
    Properties: {Name: orders.example, Type: A, AliasTarget: {DNSName: !GetAtt LB.DNSName}}
""")
    (tmp_path / "task.py").write_text(
        "import os\ndef handler(event,context): return os.getenv('DB_HOST')"
    )
    (tmp_path / "client.py").write_text(
        "import requests\ndef send(): return requests.get('https://orders.example/private')"
    )
    (tmp_path / "web.py").write_text("from client import send\nsend()")
    data = analyze_project(tmp_path, None, preview=True)
    rows = discover_sources(data, tmp_path)
    assert {r["operation"] for r in rows} == {
        "AppDeployment",
        "AppEnvironment",
        "AppDatabase",
        "AppHTTP",
        "AppWrapper",
    }
    assert all(inspect_related(tmp_path, r)["conditional"] for r in rows)
    assert any(s["kind"] == "via" for r in rows for s in r["sites"])
    assert "private" not in json.dumps(prepare(rows))
    for edge in data["edges"]:
        edge["status"] = "confirmed"
    assert not discover_sources(data, tmp_path)
