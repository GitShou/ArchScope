import json

from archscope.cli import analyze_project
from archscope.endpoints import extract


def test_python_extract_keeps_locations_without_rescanning_source(tmp_path, monkeypatch):
    import ast

    def rescan(*args):
        raise AssertionError("the full file was scanned again")

    monkeypatch.setattr(ast, "get_source_segment", rescan)
    text = (
        "log('nothing')\n" * 1000
        + "log('日本語'); requests.get(\n    'https://orders.test/private')\n"
        + "cursor.execute('SELECT * FROM orders')\n"
        + "alias.get('https://ignored.test')\n"
        + "obj.requests.get('https://ignored.test')\n"
    )
    rows = list(extract(tmp_path / "app.py", text))
    assert [(r[1], r[3]) for r in rows] == [("HTTP", 1001), ("SQL", 1003)]


def test_endpoint_syntax_error_marks_partial_only_on_relevant_input(tmp_path):
    (tmp_path / "app.yml").write_text("Resources: {Store: {Type: 'AWS::S3::Bucket'}}")
    path = tmp_path / "app.py"
    path.write_text("requests.get('https://api.example.test/private'\n")
    broken = analyze_project(tmp_path, None)
    assert broken["metadata"].get("partial")
    assert any(d["code"] == "ENDPOINT_INCOMPLETE" for d in broken["diagnostics"])
    assert "private" not in json.dumps(broken)
    for source in ["requests.get('https://api.example.test/private')", "def unrelated("]:
        path.write_text(source)
        complete = analyze_project(tmp_path, None)
        assert not complete["metadata"].get("partial")


def test_service(tmp_path):
    api = tmp_path / "api"
    worker = tmp_path / "worker"
    api.mkdir()
    worker.mkdir()
    (api / "s.yaml").write_text("apiVersion: v1\nkind: Service\nmetadata: {name: catalog}")
    (worker / "app.py").write_text("""import requests
requests.get("https://catalog.default.svc/cart?key=SECRET")
cursor.execute("SELECT SECRET from users")
# requests.get("https://comment.test")
""")
    (worker / "db.json").write_text('{"DATABASE_URL":"postgres://user:SECRET@db.test/db"}')
    (worker / "test.php").write_text("<?php curl_init('https://example.test/a');")
    (worker / "index.ts").write_text("fetch('https://orders.test/');")
    cfg = tmp_path / "project.yml"
    cfg.write_text("repositories: [{id: api, path: api},{id: worker, path: worker}]")
    g = analyze_project(tmp_path, cfg)
    assert sorted(e["kind"] for e in g["edges"]) == [
        "DB",
        "HTTP",
        "HTTP",
        "HTTP",
        "SERVICE_DNS",
        "SQL",
    ]
    assert "SECRET" not in json.dumps(g)
    assert "db.test" not in json.dumps(g)


def test_php_database_settings_and_http(tmp_path):
    from archscope.endpoints import extract

    text = """<?php
define('DB_HOST','db.example.test:3306');
$CFG->dbhost = 'moodle.test';
new PDO('mysql:dbname=HIDDEN;host=other.test;port=3306','user','password');
new \\PDO('pgsql:host=pg.test;dbname=HIDDEN');
wp_remote_get('https://service.example.test/path?token=HIDDEN');
// define('DB_HOST','commented.test');
define('DB_HOST',getenv('DYNAMIC'));
$CFG->dbhost = $dynamic;
"""
    rows = list(extract(tmp_path / "config.php", text))
    assert [r[1] for r in rows] == ["DB", "DB", "DB", "DB", "HTTP"]
    assert not any(s in str(rows) for s in [".test", "HIDDEN", "password"])


def test_cross_repository_record(tmp_path):
    provider = tmp_path / "infra"
    client = tmp_path / "consumer"
    provider.mkdir()
    client.mkdir()
    (client / "a.js").write_text("fetch('https://site.example.test/private');")
    root = tmp_path / "roots.yaml"
    root.write_text("repositories: [{id: infra, path: infra},{id: consumer, path: consumer}]")
    source = provider / "stack.yaml"
    template = """Resources:
  DNS:
    Type: AWS::Route53::RecordSet
    Properties: {Type: A, Name: SITE.example.test.}
"""
    source.write_text(template)
    g = analyze_project(tmp_path, root)
    matches = [e for e in g["edges"] if e["kind"] == "SERVICE_DNS"]
    assert len(matches) == 1 and matches[0]["status"] == "conditional"
    assert g["nodes"][matches[0]["source_id"]]["repository"] == "consumer"
    assert g["nodes"][matches[0]["target_id"]]["repository"] == "infra"
    source.write_text(
        template
        + "  Another:\n    Type: AWS::ApiGatewayV2::DomainName\n    Properties: {DomainName: site.example.test}\n"
    )
    assert not any(e["kind"] == "SERVICE_DNS" for e in analyze_project(tmp_path, root)["edges"])
