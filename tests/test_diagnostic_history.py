"""A different analysis scope cannot establish that an old finding was fixed."""

import json

import pytest

from archscope import history
from archscope.analysis import analyze_project


def test_identify_checked_variable_files_without_values(tmp_path):
    project = tmp_path / "workspace.yml"
    project.write_text("repositories:\n- {id: east, path: east}\n- {id: west, path: west}\n")
    for name in ("east", "west"):
        root = tmp_path / name
        root.mkdir()
        (root / "main.tf").write_text('resource "aws_s3_bucket" "test" {}')
        (root / "terraform.tfvars").write_text('key = "PRIVATE_INPUT"')
    for name in ("east", "west"):
        source = tmp_path / name / "terraform.tfvars"
        source.write_text("key = \n")
        data = analyze_project(tmp_path, project)
        (failure,) = [d for d in data["diagnostics"] if d["code"] == "TF_VARS_SKIPPED"]
        assert failure["file"] == "terraform.tfvars"
        assert failure["reason"] == "invalid_tfvars"
        assert failure["repository"] == name
        assert failure["scope"] not in data["metadata"]["tf_vars_checked"]
        assert data["metadata"]["partial"]
        source.write_text('key = "PRIVATE_INPUT"')
    data = analyze_project(tmp_path, project)
    stored = history.encode(data)
    assert "PRIVATE_INPUT" not in stored
    restored = history.decode(stored, 0)
    assert restored["metadata"]["tf_vars_checked"] == {
        key: ["terraform.tfvars"] for key in data["metadata"]["roots"]
    }


def coverage():
    totals = {"roots": 1, "analyzed": 1, "skipped": 0}
    return {
        **totals,
        "repository": "east",
        "mode": "auto",
        "excluded_files": 0,
        "by_kind": {"terraform": totals, "cfn": dict.fromkeys(totals, 0)},
    }


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("iac_coverage", {}),
        ("iac_coverage", [{**coverage(), "by_kind": {}}]),
        ("iac_coverage", [{**coverage(), "by_kind": {"terraform": "PRIVATE"}}]),
        ("iac_coverage", [{**coverage(), "analyzed": False}]),
        ("iac_coverage", [{**coverage(), "skipped": 1}]),
        ("iac_coverage", [{**coverage(), "roots": 2, "analyzed": 2}]),
        ("tf_vars_checked", {"east": "PRIVATE"}),
        ("templates", [None]),
        ("repositories", {"name": "PRIVATE"}),
        ("non_templates", [{"name": "PRIVATE"}]),
    ],
)
def test_damaged_optional_scope_can_be_read_but_not_used_for_resolution(field, bad):
    raw = {
        "metadata": {field: bad},
        "nodes": {"a": {"type": "AWS::S3::Bucket"}},
        "diagnostics": [{"code": "APPLICATION_LIMIT"}],
    }
    graph = history.decode(json.dumps(raw), 0)
    assert field not in graph["metadata"]
    assert graph["metadata"]["partial"]
    assert "a" in graph["nodes"]
    assert [d["code"] for d in graph["diagnostics"]] == ["APPLICATION_LIMIT", "DIAGNOSTIC_INVALID"]
    assert "PRIVATE" not in history.encode(graph)
    assert history.decode(history.encode(graph), 0)["diagnostics"] == graph["diagnostics"]


def test_prior_coverage_can_store_totals_without_per_kind_details():
    row = coverage()
    row.pop("by_kind")
    raw = {"nodes": {}, "metadata": {"iac_coverage": [row]}}
    decoded = history.decode(json.dumps(raw), 0)
    assert decoded["metadata"]["iac_coverage"] == [row]
    assert not decoded["metadata"].get("partial")


@pytest.mark.parametrize(
    "damage",
    [
        {"source": {"template": "example.yml", "line": []}},
        {"source_entity": {}},
        {"path": False},
        {"direct_target": []},
        {"direct_target_id": {"unexpected": "PRIVATE"}},
        {"resolved_target_ids": [{}]},
    ],
)
def test_only_damaged_reference_is_excluded_from_detail_labels(damage):
    from archscope.diagnostic_labels import label_diagnostics

    ref = {"source_entity": "a", "path": "/x", "status": "unresolved"}
    raw = {"nodes": {}, "references": {"one": ref, "two": {**ref, **damage}}, "diagnostics": []}
    graph = history.decode(json.dumps(raw), 0)
    label_diagnostics(graph)
    assert [row["code"] for row in graph["diagnostics"]] == [
        "DIAGNOSTIC_INVALID",
        "REFERENCE_UNRESOLVED",
    ]
    assert graph["metadata"]["partial"]
    assert list(graph["references"]) == ["one"]
    assert "PRIVATE" not in history.encode(graph)
