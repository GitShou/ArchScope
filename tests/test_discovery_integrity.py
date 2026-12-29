"""Changes in syntax or module reachability are not proof of deletion."""

import json

import pytest
from fastapi import HTTPException

from archscope.analysis import analyze_project
from archscope.ci_review import difference, snapshot
from archscope.discover import discover
from archscope.input_files import MAX_FILE_BYTES, OMISSIONS, SNAPSHOT_VERSION
from archscope.web import compare
from archscope.workspace import NoAnalysisTargets

KEEP = 'resource "aws_s3_bucket" "keep" {}'


def assert_partial(before, after):
    assert after["metadata"]["partial"]
    with pytest.raises(HTTPException) as blocked:
        compare(before, after)
    assert blocked.value.status_code == 409
    assert difference(snapshot(before, "a", 1), snapshot(after, "b", 1), "a") == {
        "status": "partial"
    }


def test_cloudformation_custom_type_does_not_depend_on_comments(tmp_path):
    (tmp_path / "main.tf").write_text(KEEP)
    source = tmp_path / "custom.yaml"
    body = "Resources:\n  Tag:\n    Type: Custom::Tag\n    Properties: {ServiceToken: aaa}"
    source.write_text("# AWS::CloudFormation::CustomResource\n" + body)
    before = analyze_project(tmp_path, None)
    source.write_text(body)
    after = analyze_project(tmp_path, None)
    assert len(after["nodes"]) == 2
    assert not after["metadata"].get("partial")
    assert compare(before, after) == []
    source.write_text(body + "\n  Store: {Type: 'AWS::S3::Bucket'}")
    (deleted,) = compare(analyze_project(tmp_path, None), after)
    assert deleted["status"] == "removed" and deleted["key"][1].endswith("#Store")


def test_json_escaped_declarations_keep_nested_stack_identity(tmp_path):
    child = tmp_path / "child.json"
    parent = tmp_path / "parent.json"
    child.write_text('{"Resources":{"Store":{"Type":"AWS::S3::Bucket"}}}')
    parent.write_text(
        '{"Resources":{"Nest":{"Type":"AWS::CloudFormation::Stack",'
        '"Properties":{"TemplateURL":"child.json"}}}}'
    )
    before = analyze_project(tmp_path, None)
    for f in (child, parent):
        f.write_text(
            f.read_text().replace("::", r"\u003a\u003a").replace("Resources", r"Resour\u0063es")
        )
    after = analyze_project(tmp_path, None)
    assert [x["path"] for x in discover(tmp_path)["roots"]] == ["parent.json"]
    assert len(after["nodes"]) == 2
    assert compare(before, after) == []


@pytest.mark.parametrize("broken", ["Resouces:", "Resources"])
def test_broken_cloudformation_header_blocks_deletions(tmp_path, broken):
    (tmp_path / "main.tf").write_text(KEEP)
    source = tmp_path / "bucket.yml"
    template = "AWSTemplateFormatVersion: '2010-09-09'\nResources:\n  A:\n    Type: AWS::S3::Bucket"
    source.write_text(template)
    before = analyze_project(tmp_path, None)
    source.write_text(template.replace("Resources:", broken))
    after = analyze_project(tmp_path, None)
    assert_partial(before, after)
    assert any(d.get("reason") == "invalid_template" for d in after["diagnostics"])


@pytest.mark.parametrize("workspace", [False, True])
def test_unrecognized_document_blocks_only_for_a_previous_template(tmp_path, workspace):
    base = tmp_path
    config = None
    if workspace:
        config = tmp_path / "workspace.yml"
        config.write_text("repositories: [{id: one, path: one}, {id: two, path: two}]")
        base = tmp_path / "two"
        base.mkdir()
        other = tmp_path / "one"
        other.mkdir()
        (other / "main.tf").write_text(KEEP)
        (other / "bucket.yml").write_text("unrelated: config")
    (base / "main.tf").write_text(KEEP)
    source = base / "bucket.yml"
    source.write_text("Resources:\n  A:\n    Type: AWS::S3::Bucket")
    before = analyze_project(tmp_path, config)
    source.write_text("truncated")
    after = analyze_project(tmp_path, config)
    assert "bucket.yml" not in json.dumps(after["metadata"])
    with pytest.raises(HTTPException) as blocked:
        compare(before, after)
    assert blocked.value.status_code == 409
    source.unlink()
    (deleted,) = compare(before, analyze_project(tmp_path, config))
    assert deleted["status"] == "removed"


def test_dead_module_cycle_blocks_removal_and_reports_its_descendants(tmp_path):
    root = tmp_path / "main.tf"
    root.write_text(KEEP)
    for name in ("a", "b", "child"):
        (tmp_path / name).mkdir()
    (tmp_path / "child/main.tf").write_text(KEEP)
    (tmp_path / "a/main.tf").write_text(KEEP + '\nmodule "b" {source="../b"}')
    b = tmp_path / "b/main.tf"
    body = KEEP + '\nmodule "child" {source="../child"}'
    b.write_text(body)
    before = analyze_project(tmp_path, None)
    assert len(before["nodes"]) == 4
    b.write_text(body + '\nmodule "a" {source="../a"}')
    after = analyze_project(tmp_path, None)
    assert_partial(before, after)
    assert len(after["nodes"]) == 1
    assert {d["scope"] for d in after["diagnostics"] if d["code"] == "TF_MODULE_UNREACHABLE"} == {
        "a",
        "b",
        "child",
    }
    root.unlink()
    with pytest.raises(NoAnalysisTargets) as exc:
        analyze_project(tmp_path, None)
    assert "循環" in exc.value.user_message()
    root.write_text(KEEP)
    b.write_text(body)
    assert compare(before, analyze_project(tmp_path, None)) == []


@pytest.mark.parametrize("size", [600_000, MAX_FILE_BYTES + 1])
def test_large_dependency_locks_do_not_taint_application_or_iac(tmp_path, size):
    (tmp_path / "main.tf").write_text(KEEP)
    before = analyze_project(tmp_path, None)
    app = tmp_path / "web"
    app.mkdir()
    for name in ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml"):
        (app / name).write_text('{"lockfileVersion": 3}' + " " * size)
    after = analyze_project(tmp_path, None)
    assert not after["diagnostics"] and not after["metadata"].get("partial")
    assert compare(before, after) == []
    # The exclusion is intentionally narrow: large arbitrary JSON still needs review.
    (app / "package-lock.json").rename(app / "other-lock.json")
    assert_partial(before, analyze_project(tmp_path, None))


def test_known_locks_in_older_git_omission_marker_are_ignored(tmp_path):
    repo = tmp_path / SNAPSHOT_VERSION / ("a" * 40)
    repo.mkdir(parents=True)
    (repo / "main.tf").write_text(KEEP)
    (repo / OMISSIONS).write_text(
        json.dumps({"files": {"web/package-lock.json": "size"}, "truncated": False})
    )
    graph = analyze_project(repo, None)
    assert not graph["diagnostics"] and not graph["metadata"].get("partial")
    assert graph["metadata"]["iac_coverage"][0]["excluded_files"] == 0
