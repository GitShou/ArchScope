"""Synthetic, file-only inputs. No browser, network or user database."""

import json
import os
import sqlite3
from contextlib import closing
from subprocess import CompletedProcess
from uuid import uuid4

import pytest

from archscope import cli, diagram_revision, history, html_cli


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    static = tmp_path / "trusted"
    static.mkdir()
    monkeypatch.setattr(html_cli, "STATIC", static)
    for name in ("app.js", "app.css", "cliSnapshot.js"):
        (static / name).write_text(name)
    node = static / ("node.exe" if os.name == "nt" else "node")
    node.touch(mode=0o755)
    captured = []

    def launch(cmd, **kwargs):
        assert cmd == [node, "--no-addons", static / "cliSnapshot.js"]
        assert kwargs["cwd"] == static
        assert not kwargs.get("shell")
        assert set(kwargs["env"]) <= {"SystemRoot", "WINDIR"}
        captured.append(json.loads(kwargs["input"]))
        return CompletedProcess(cmd, 0, stdout=b"<!doctype html>viewer")

    monkeypatch.setenv("NODE_OPTIONS", "--require=never-run-this.js")
    monkeypatch.setenv("PATH", os.pathsep.join((".", str(static))))
    monkeypatch.setattr(html_cli.subprocess, "run", launch)
    return captured


def test_static_html_and_diagnostic_counts(tmp_path, monkeypatch, capsys, bundle):
    repo = tmp_path / "checkout"
    repo.mkdir()
    (repo / "template.yaml").write_text("Resources:\n  Files:\n    Type: AWS::S3::Bucket\n")
    (repo / "node_modules").mkdir()
    (repo / "node.exe").write_bytes(b"untrusted")
    (repo / "node").touch(mode=0o755)
    monkeypatch.setenv("PATH", str(repo) + os.pathsep + os.environ["PATH"])
    output = tmp_path / "out" / "test.html"
    summary = output.with_suffix(".json")
    args = [
        "html",
        "--repo",
        str(repo),
        "--output",
        str(output),
        "--summary",
        str(summary),
        "--depth",
        "2",
        "--mode",
        "aws",
    ]
    assert cli.main(args) == 0
    assert output.read_bytes() == b"<!doctype html>viewer"
    counts = json.loads(summary.read_bytes())
    assert counts["resources"] == 1 and not counts["partial"]
    assert set(counts) == {"resources", "edges", "diagnostics", "warnings", "partial"}
    assert json.loads(capsys.readouterr().out) == counts
    assert len(bundle) == 1
    assert (bundle[0]["mode"], bundle[0]["depth"], bundle[0]["level"]) == (1, 2, "team")
    assert "_source_bindings" not in bundle[0]["graph"]
    assert not (output.parent / "architecture.json").exists()
    assert cli.main(args) == 2
    assert len(bundle) == 1


def test_named_diagram_read_only_and_pinned_revision(tmp_path, bundle):
    db = tmp_path / "sample.db"
    uid = "d-" + str(uuid4())
    diagram_revision.initialize(db)
    edit = {"pins": {"a": {"x": 320, "y": 60}}, "hidden": [], "muted": [], "added": []}
    graph = {"metadata": {}, "nodes": {"a": {"type": "AWS::S3::Bucket"}}, "edges": []}
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE layouts(scope,mode,repository,instances,revision,content)")
        conn.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY,scope,stamp,partial,data)")
        conn.execute("CREATE TABLE annotations(scope,node,kind,label,note)")
        conn.execute("CREATE TABLE reviews(scope,digest,decision)")
        conn.execute("INSERT INTO runs VALUES(4,'alpha',1,0,?)", (history.encode(graph),))
        conn.execute(
            "INSERT INTO diagrams(scope,run_id,mode,repository,instances,diagram,revision,"
            "content,notes) VALUES('alpha',4,1,'site',0,?,3,?,?)",
            (
                uid,
                json.dumps({"version": 1, "edit": edit}),
                json.dumps(
                    {
                        "roles": {"a": "Entry"},
                        "changes": [],
                        "evidence": {},
                        "intents": [],
                    }
                ),
            ),
        )
    before = db.read_bytes()
    out = tmp_path / "run.html"
    args = ["html", "--database", str(db), "--run", "4", "--diagram", uid, "--output", str(out)]
    for bad in ([], ["--revision", "2"], ["--revision", "3", "--mode", "system"]):
        assert cli.main(args + bad) == 2
        assert not out.exists()
    assert cli.main(args + ["--revision", "3"]) == 0
    assert len(bundle) == 1
    assert bundle[0]["roles"] == {"a": "Entry"}
    assert bundle[0]["edit"]["pins"] == edit["pins"]
    assert bundle[0]["mode"] == 1 and bundle[0]["repository"] == "site"
    assert db.read_bytes() == before


def test_cli_failure_no_raw_message_or_artifact(tmp_path, monkeypatch, capsys, bundle):
    def fail(*args, **kwargs):
        raise ValueError("SECRET")

    monkeypatch.setattr(html_cli, "analyze_project", fail)
    dest = tmp_path / "failure.html"
    assert cli.main(["html", "--repo", str(tmp_path), "--output", str(dest)]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "SECRET" not in captured.err
    assert not bundle and not dest.exists()


def test_no_guessing_the_aws_target_of_a_saved_comparison(tmp_path, monkeypatch, capsys, bundle):
    source = {"mode": 9, "graph": {"targets": [{"comparison": []}, {"comparison": []}]}}
    monkeypatch.setattr(html_cli, "_source", lambda _: source)
    dest = tmp_path / "ambiguous.html"
    assert (
        cli.main(["html", "--database", str(tmp_path / "history.db"), "--output", str(dest)]) == 2
    )
    assert "複数の AWS" in capsys.readouterr().err
    assert not bundle and not dest.exists()
