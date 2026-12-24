"""Executable statements only, with shared logical tables scoped to their definitions."""

import json
from pathlib import Path

import pytest

from archscope.analysis import analyze_project
from archscope.table_access import pg_table


def test_local_express_and_command_line_share_table_not_http():
    base = Path(__file__).parents[1] / "docs/fixtures/legacy-orders"
    graph = analyze_project(base, None)
    routes = {}
    cli = {}
    tables = set()
    for flow in graph["application"]["flows"]:
        steps = flow["steps"]
        (db,) = (step for step in steps if step["kind"] == "database")
        assert db["status"] == "unresolved" and db["label"].endswith(" ・ orders")
        tables.add(db["node"])
        if flow["status"] == "operation":
            assert steps[0]["file"] == "batch/close-day.js"
            assert "別プロセス候補" in steps[0]["label"]
            assert not any(s["kind"] in {"route", "http"} for s in steps)
            cli[db["line"]] = db["label"].split()[1]
        else:
            routes[flow["method"], flow["path"]] = db["line"]
    assert cli == {7: "UPDATE", 16: "SELECT"}
    assert routes == {
        ("GET", "/orders/:id"): 9,
        ("GET", "/api/orders/:id"): 9,
        ("GET", "/reports/daily"): 49,
        ("POST", "/orders/:id"): 35,
        ("POST", "/api/orders/:id"): 71,
    }
    (table,) = tables
    assert graph["nodes"][table]["source"]["template"] == "lib/db.js"
    assert "ORDERS_DATABASE_URL" not in json.dumps(graph)


def test_same_table_different_pool_and_non_entry_function(tmp_path):
    (tmp_path / "source.js").write_text("""
const Pool = require("pg").Pool;
const a = new Pool(), b = new Pool();
function main(day){ a.query("SELECT sensitive_column FROM sales WHERE day = $1", [day]) }
function idle(){ b.query("SELECT * FROM sales") }
main(process.argv[2])
""")
    graph = analyze_project(tmp_path, None)
    flows = graph["application"]["flows"]
    assert len({f["steps"][-1]["node"] for f in flows}) == 2
    assert sum("別プロセス候補" in f["path"] for f in flows) == 1
    assert "sensitive_column" not in json.dumps(graph)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT (SELECT x FROM inner_table) FROM outer_table",
        "SELECT ' FROM fake ' FROM real",
        "SELECT id FROM fake; SELECT id FROM real",
        "SELECT id FROM fn_table()",
        "SELECT id FROM fake /* note */",
    ],
)
def test_ambiguous_sql_has_no_table(sql):
    assert pg_table(sql, "SELECT") is None


PHP = """<?php
class Query {
    static function getSingletonInstance() { return new Query(); }
    function select($cols, $from) {}
    function update($table, $record) {}
}
class Worker {
    function sweep() {
        $q =& Query::getSingletonInstance();
        $rows = $q->select('secret_name', 'sales');
        foreach ($rows as $row) { $this->close($row); }
    }
    function close($row) {
        $q = Query::getSingletonInstance();
        $table = 'sales';
        $q->update($table, $row);
    }
}
class Page {
    function process() {
        $worker = new Worker();
        if ($enabled) { $this->apply($worker); }
    }
    function apply(&$job) { $job->sweep(); }
}
class PageEx extends Page {
    function process() { parent::process(); }
}
$page = new PageEx();
$page->process();
"""


def test_php_screen_traces_helper_without_fabricated_service(tmp_path):
    (tmp_path / "index.php").write_text(PHP)
    (tmp_path / "schema.sql").write_text(
        "/* CREATE TABLE sales (id int); */\nCREATE TABLE sales (id int);"
    )
    (tmp_path / "summary.php").write_text("""<?php
class Summary extends Missing {
    function action() { $job = new Worker(); $job->sweep(); }
}
""")
    graph = analyze_project(tmp_path, None)
    flows = {f["path"]: f for f in graph["application"]["flows"]}
    main = flows["index.php"]["steps"]
    assert [s["label"] for s in main] == [
        "index.php",
        "PageEx::process",
        "Page::process",
        "Page::apply",
        "Worker::sweep",
        "SELECT ・ sales",
        "Worker::close",
        "UPDATE ・ sales",
    ]
    assert main[3]["branch"] == "if" and main[6]["branch"] == "foreach"
    assert main[6]["caller"] == 4
    summary = flows["Summary::action"]
    assert "呼び出し元" in summary["reason"]
    table = main[-1]["node"]
    assert table == main[5]["node"] == summary["steps"][-1]["node"]
    assert graph["nodes"][table]["source"] == {"template": "schema.sql", "line": 2}
    assert all(s["status"] == "unresolved" for s in (main[5], main[-1]))
    assert {e["kind"] for e in graph["edges"]} == {"APP_CALL", "APP_STORAGE"}
    assert "secret_name" not in json.dumps(graph)


@pytest.mark.parametrize("change", ["duplicate", "dynamic", "other", "comment"])
def test_php_requires_unambiguous_table_and_query(tmp_path, change):
    ddl = "CREATE TABLE sales (id int);\n"
    php = PHP
    if change == "duplicate":
        ddl += ddl
    if change == "dynamic":
        php = php.replace("'sales'", "$_POST['sales']")
    if change == "other":
        php = php.replace("Query::getSingletonInstance()", "new Other()")
    if change == "comment":
        ddl = "-- " + ddl
    (tmp_path / "schema.sql").write_text(ddl)
    (tmp_path / "index.php").write_text(php)
    graph = analyze_project(tmp_path, None)
    assert not graph["application"]["flows"]


@pytest.mark.parametrize(
    ("statement", "found"),
    [
        ("throw new RuntimeException(); $q->select('*', 'sales');", False),
        ("if (false) {} else { $q->select('*', 'sales'); }", True),
        ("if ($enabled) { $t = 'sales'; } $q->select('*', $t);", False),
        ("if ($enabled) { $t = 'sales'; $q->select('*', $t); }", True),
    ],
)
def test_php_query_stays_inside_its_branch(tmp_path, statement, found):
    (tmp_path / "schema.sql").write_text("CREATE TABLE sales (id int);\n")
    (tmp_path / "index.php").write_text(
        PHP.split("class Worker")[0] + "$q = Query::getSingletonInstance(); " + statement
    )
    graph = analyze_project(tmp_path, None)
    assert bool(graph["application"]["flows"]) == found
