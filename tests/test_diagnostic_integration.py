"""Regression cases for the local view, live comparison model and both AI consumers."""

import json

from archscope.analysis import analyze_project
from archscope.aws import compare
from archscope.diagnostic_labels import label_diagnostics
from archscope.diagnostic_records import diagnostic_records
from archscope.diagram_diagnostics import selected_diagnostics
from archscope.investigation_plan import make_plan
from archscope.reconciliation import record_coverage


def test_one_occurrence_per_reference_in_each_consumer(tmp_path):
    # Redacted paths in compact JSON can share a site with no line number.
    path = tmp_path / "api.json"
    data = {
        "Type": "AWS::S3::Bucket",
        "Properties": {"Foo": {"Ref": "Missing"}, "Bar": {"Ref": "Other"}},
    }
    path.write_text(json.dumps({"Resources": {"Store": data}}))
    g = analyze_project(tmp_path, None)
    (node,) = g["nodes"]
    keys = set()
    rows = diagnostic_records(g)
    assert len(rows) == 2
    for d in rows:
        assert len(d["ref_ids"]) == 1
        keys.add(d["issue_key"])
    assert len(keys) == 2
    assert len(make_plan(g, [], 1, node)["unresolved"]) == 2
    (summary,) = selected_diagnostics(g, {node})[node]
    assert summary["count"] == 2 and "Missing" not in str(summary)
    label_diagnostics(g)
    assert len(g["diagnostics"]) == 2
    del data["Properties"]["Bar"]
    path.write_text(json.dumps({"Resources": {"Store": data}}))
    single = analyze_project(tmp_path, None)
    assert len(make_plan(single, [], 1)["unresolved"]) == 1
    assert diagnostic_records(single)[0]["issue_key"] in keys


def test_aggregated_counts_and_explanations_are_preserved_with_no_raw_values():
    g = {
        "nodes": {"n": {}},
        "diagnostics": [
            {"code": "CFN_DYNAMIC_UNRESOLVED", "count": 2, "scope": "n"},
            {"code": "TF_EXPRESSION_UNRESOLVED", "scope": "n", "reason": "unsupported_function"},
        ],
    }
    first, second = selected_diagnostics(g, {"n"})["n"]
    assert first["count"] == 2
    assert second["reason"] == "unsupported"
    assert selected_diagnostics(g, set()) == {}


def test_no_collection_empty_collection_and_identity_changes_are_distinct():
    kind = "AWS::S3::Bucket"
    nodes = {n: {"id": n, "type": kind, "logical_id": n} for n in "AB"}

    def diagnose(coverage, manual):
        snapshot = {"coverage": coverage, "items": []}
        graph = {"nodes": nodes, "diagnostics": []}
        record_coverage(graph, snapshot, comparison=compare(nodes, snapshot, manual))
        (row,) = graph["diagnostics"]
        return row

    full = {kind: "complete"}
    assert diagnose({}, {})["code"] == "AWS_COVERAGE_MISSING"
    assert diagnose(full, {})["code"] == "AWS_MATCH_UNKNOWN"
    a = diagnose(full, {"A": "private"})
    assert "private" not in str(a)
    assert a["issue_key"] != diagnose(full, {"B": "private"})["issue_key"]


def test_multiple_repositories_keep_important_examples_and_comparable_identities(tmp_path):
    config = tmp_path / "workspace.yaml"
    config.write_text("repositories:\n- {id: app, path: app}\n- {id: ops, path: ops}\n")
    app, ops = tmp_path / "app", tmp_path / "ops"
    app.mkdir()
    ops.mkdir()
    (ops / "main.tf").write_text('resource "aws_s3_bucket" "logs" {}')
    (app / "api.yaml").write_text("Resources:\n  Topic: {Type: AWS::SNS::Topic}\n")
    for i in range(120):
        (app / f"{i}.test.ts").write_text("")
    legacy = app / "zz.java"
    legacy.write_text("")
    (app / "z.ts").write_text(" " * 600000)

    def run():
        data = analyze_project(tmp_path, config)
        assert data["metadata"]["partial"]
        report = next(r for r in data["application"]["repositories"] if r["id"] == "app")
        examples = {r["file"] for r in report["issues"]}
        assert len(examples) <= 100 and "z.ts" in examples and legacy.name in examples
        assert report["issue_counts"]["excluded"] == 120
        return report["unsupported_key"]

    previous = run()
    legacy = legacy.rename(app / "other.java")
    assert run() != previous
