"""A missing IaC input must not turn into a successful 'removed' result."""

import io
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest

from archscope import git_source
from archscope.analysis import analyze_project, analyze_single
from archscope.cli import main
from archscope.input_files import MAX_FILE_BYTES, OMISSIONS, SNAPSHOT_VERSION

GOOD = 'resource "aws_s3_bucket" "retained" {}'


def test_cli_reports_all_unreadable_inputs_without_leaking_paths(tmp_path, capsys):
    project = tmp_path / "workspace.yml"
    project.write_text("repositories: [{id: one, path: one}, {id: two, path: two}]")
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    (tmp_path / "one" / "NEVER_RETAIN.tf").write_bytes(b"\xff")
    with (tmp_path / "two" / "other.tf").open("wb") as stream:
        stream.truncate(MAX_FILE_BYTES + 1)
    result = main(["generate", "--repo", str(tmp_path), "--config", str(project), "--preview"])
    output = capsys.readouterr()
    assert result == 1 and not output.out
    assert "4 MiB" in output.err and "UTF-8" in output.err
    assert "NEVER_RETAIN" not in output.err and str(tmp_path) not in output.err


def assert_incomplete(graph, file, reason):
    assert [node["logical_id"] for node in graph["nodes"].values()] == ["aws_s3_bucket.retained"]
    assert graph["metadata"].get("partial")
    assert any(
        d["code"] == "IAC_FILE_SKIPPED" and d["scope"] == file and d["reason"] == reason
        for d in graph["diagnostics"]
    )
    assert "NEVER_RETAIN" not in json.dumps(graph)


@pytest.mark.parametrize("reason", ["size", "encoding", "read_error"])
def test_missing_terraform_root_is_diagnosed(tmp_path, reason, monkeypatch):
    (tmp_path / "main.tf").write_text(GOOD)
    other = tmp_path / "other" / "service.tf"
    other.parent.mkdir()
    other.write_bytes(b"NEVER_RETAIN\xff")
    if reason == "size":
        with other.open("ab") as stream:
            stream.truncate(MAX_FILE_BYTES + 1)
    elif reason == "read_error":
        read = Path.read_text

        def denied(path, *args, **kwargs):
            if path == other:
                raise PermissionError("NEVER_RETAIN")
            return read(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", denied)
    assert_incomplete(analyze_single(tmp_path, {}), "other/service.tf", reason)


@pytest.mark.parametrize("reason", ["size", "link"])
def test_omitted_git_snapshot_terraform_input_is_diagnosed(tmp_path, monkeypatch, reason):
    snapshot = tmp_path / SNAPSHOT_VERSION / ("a" * 40)
    snapshot.mkdir(parents=True)
    archive = io.BytesIO()
    monkeypatch.setattr(git_source, "MAX_FILE_BYTES", 100)
    with ZipFile(archive, "w") as zip_file:
        zip_file.writestr("main.tf", GOOD)
        omitted = ZipInfo("other/service.tf")
        if reason == "link":
            omitted.external_attr = 0o120777 << 16
        zip_file.writestr(omitted, "NEVER_RETAIN" * 10)
    git_source.export(archive, snapshot)
    assert not (snapshot / "other/service.tf").exists()
    assert_incomplete(analyze_single(snapshot, {}), "other/service.tf", reason)


@pytest.mark.parametrize("bad", [{"files": {}, "truncated": True}, {"files": {"../x.tf": "size"}}])
def test_incomplete_snapshot_marker_is_safe_and_visible(tmp_path, bad):
    snapshot = tmp_path / SNAPSHOT_VERSION / ("b" * 40)
    snapshot.mkdir(parents=True)
    (snapshot / "main.tf").write_text(GOOD)
    (snapshot / OMISSIONS).write_text(json.dumps(bad))
    graph = analyze_single(snapshot, {})
    assert graph["metadata"].get("partial")
    assert any(d["code"] == "IAC_OMISSIONS_INCOMPLETE" for d in graph["diagnostics"])
    assert "../x.tf" not in json.dumps(graph)


def test_explicit_selection_and_excluded_paths_are_respected(tmp_path):
    directory = tmp_path / "infra"
    directory.mkdir()
    (directory / "main.tf").write_text(GOOD)
    ignored = tmp_path / "node_modules"
    ignored.mkdir()
    (ignored / "skip.tf").write_bytes(b"NEVER_RETAIN\xff")
    (tmp_path / OMISSIONS).write_text("not a snapshot")
    assert not analyze_single(tmp_path, {})["metadata"].get("partial")
    (tmp_path / "unrelated.tf").write_bytes(b"NEVER_RETAIN\xff")
    options = {"roots": [{"kind": "terraform", "path": "infra", "id": "main"}]}
    assert not analyze_single(tmp_path, options)["metadata"].get("partial")


@pytest.mark.parametrize("folder", ["infra", "module", "unselected"])
def test_snapshot_reports_omissions_only_in_selected_terraform_modules(tmp_path, folder):
    snapshot = tmp_path / SNAPSHOT_VERSION / ("a" * 40)
    snapshot.mkdir(parents=True)
    archive = io.BytesIO()
    with ZipFile(archive, "w") as zip_file:
        zip_file.writestr("infra/main.tf", GOOD + '\nmodule "child" { source = "../module" }')
        zip_file.writestr("module/main.tf", 'resource "aws_s3_bucket" "child" {}')
        omitted = ZipInfo(folder + "/more.tf")
        omitted.external_attr = 0o120777 << 16
        zip_file.writestr(omitted, "NEVER_RETAIN")
    git_source.export(archive, snapshot)
    options = {"roots": [{"kind": "terraform", "path": "infra", "id": "main"}]}
    graph = analyze_single(snapshot, options)
    assert len(graph["nodes"]) == 2
    assert "NEVER_RETAIN" not in json.dumps(graph)
    if folder == "unselected":
        assert not graph["metadata"].get("partial")
    else:
        assert graph["metadata"].get("partial"), graph["metadata"]["templates"]
        assert graph["metadata"]["iac_coverage"][0]["excluded_files"] == 1


def test_coverage_counts_roots_separately_from_excluded_files(tmp_path):
    (tmp_path / "main.tf").write_text(GOOD)
    (tmp_path / "app.yaml").write_text("Resources: {App: {Type: 'AWS::S3::Bucket'}}")
    (tmp_path / "broken.yaml").write_text("Resources: {Bad: {Type: AWS::S3::Bucket")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "ignored.tf").write_bytes(b"\xff")
    (tmp_path / "other" / "comments.tf").write_text("# old\n /* deleted */ // ok\n")
    graph = analyze_single(tmp_path, {})
    assert graph["metadata"]["iac_coverage"] == [
        {
            "repository": "main",
            "mode": "auto",
            "roots": 3,
            "analyzed": 2,
            "skipped": 1,
            "excluded_files": 1,
            "by_kind": {
                "cfn": {"roots": 2, "analyzed": 1, "skipped": 1},
                "terraform": {"roots": 1, "analyzed": 1, "skipped": 0},
            },
        }
    ]
    failed = [d for d in graph["diagnostics"] if d["code"] == "ROOT_SKIPPED"]
    assert [d["file"] for d in failed] == ["broken.yaml"]


def test_coverage_retains_empty_and_failed_repositories(tmp_path):
    for name in ("ok", "invalid", "missing"):
        (tmp_path / name).mkdir()
    (tmp_path / "ok" / "main.tf").write_text(GOOD)
    (tmp_path / "invalid" / "broken.yaml").write_text("Resources: {Bad: {Type: AWS::S3::Bucket")
    (tmp_path / "missing" / "ignored.tf").write_bytes(b"\xff")
    config = tmp_path / "workspace.yml"
    config.write_text(
        "repositories:\n"
        "- {id: ok, path: ok, roots: [{kind: terraform, id: main, path: .}]}\n"
        "- {id: invalid, path: invalid}\n"
        "- {id: missing, path: missing}\n"
    )
    graph = analyze_project(tmp_path, config)
    rows = {c["repository"]: c for c in graph["metadata"]["iac_coverage"]}
    assert rows["ok"]["mode"] == "explicit" and rows["ok"]["analyzed"] == 1
    assert rows["invalid"]["skipped"] == rows["invalid"]["roots"] == 1
    assert rows["missing"]["roots"] == 0 and rows["missing"]["excluded_files"] == 1
    errors = [d for d in graph["diagnostics"] if d["code"] == "ROOT_SKIPPED"]
    assert [(d["repository"], d["file"]) for d in errors] == [("invalid", "broken.yaml")]
