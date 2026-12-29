"""A skipped Terraform input must never be interpreted as a deletion."""

from collections import OrderedDict
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

import pytest
from fastapi import HTTPException

from archscope import git_source, history, jobs
from archscope.analysis import analyze_project, analyze_single
from archscope.ci_review import difference, snapshot
from archscope.input_files import MAX_FILE_BYTES, SNAPSHOT_VERSION
from archscope.web import compare


def test_explicit_git_omission_respects_platform_directory_case(tmp_path):
    options = {"roots": [{"kind": "terraform", "path": "infra", "id": "main"}]}

    def export(revision, link):
        root = tmp_path / SNAPSHOT_VERSION / (revision * 40)
        root.mkdir(parents=True)
        archive = BytesIO()
        with ZipFile(archive, "w") as files:
            files.writestr("infra/main.tf", 'resource "aws_s3_bucket" "keep" {}')
            extra = ZipInfo("INFRA/more.tf")
            if link:
                extra.external_attr = 0o120777 << 16
            files.writestr(extra, "ignored" if link else 'resource "aws_s3_bucket" "old" {}')
        git_source.export(archive, root)
        return root

    before = analyze_single(export("a", False), options)
    omitted = export("b", True)
    after = analyze_single(omitted, options)
    assert len(after["nodes"]) == 1
    if Path("infra") == Path("INFRA"):
        assert len(before["nodes"]) == 2
        assert after["metadata"].get("partial")
        assert after["metadata"]["iac_coverage"][0]["excluded_files"] == 1
        with pytest.raises(HTTPException) as blocked:
            compare(before, after)
        assert blocked.value.status_code == 409
    else:
        # On Linux the uppercase directory is outside the selected module.
        assert not after["metadata"].get("partial")
        assert compare(before, after) == []
    assert analyze_single(omitted, {})["metadata"].get("partial")


def test_explicit_git_omissions_match_terraform_variable_globs(tmp_path):
    root = tmp_path / SNAPSHOT_VERSION / ("a" * 40)
    root.mkdir(parents=True)
    uppercase = {
        "infra/TERRAFORM.TFVARS",
        "infra/TERRAFORM.TFVARS.JSON",
        "infra/TEST.AUTO.TFVARS",
        "infra/TEST.AUTO.TFVARS.JSON",
    }
    archive = BytesIO()
    with ZipFile(archive, "w") as files:
        files.writestr("infra/main.tf", 'resource "aws_s3_bucket" "keep" {}')
        for name in sorted(uppercase | {"infra/lower.auto.tfvars", "infra/custom.tfvars"}):
            link = ZipInfo(name)
            link.external_attr = 0o120777 << 16
            files.writestr(link, "ignored")
    git_source.export(archive, root)
    options = {"roots": [{"kind": "terraform", "path": "infra", "id": "main"}]}
    result = analyze_single(root, options)
    expected = {"infra/lower.auto.tfvars"}
    if Path("infra") == Path("INFRA"):
        expected.update(uppercase)
    assert {
        d["scope"] for d in result["diagnostics"] if d["code"] == "IAC_FILE_SKIPPED"
    } == expected


def test_terraform_discovery_does_not_mistake_changed_syntax_for_deletion(tmp_path):
    (tmp_path / "main.tf").write_text('resource "aws_s3_bucket" "keep" {}')
    file = tmp_path / "storage/main.tf"
    file.parent.mkdir()
    file.write_text('resource "aws_s3_bucket" "store" {}')
    before = analyze_project(tmp_path, None)
    assert len(before["nodes"]) == 2

    # The resolver accepts unquoted identifiers. Changing the label syntax
    # must not make this directory disappear from automatic root discovery.
    file.write_text("resource aws_s3_bucket store {}")
    valid = analyze_project(tmp_path, None)
    assert not valid["metadata"].get("partial")
    assert compare(before, valid) == []

    # A truncated file lacks even a recognizable resource declaration.
    file.write_text("resource")
    broken = analyze_project(tmp_path, None)
    assert broken["metadata"].get("partial")
    assert len(broken["nodes"]) == 1
    with pytest.raises(HTTPException) as blocked:
        compare(before, broken)
    assert blocked.value.status_code == 409


@pytest.mark.parametrize("reason", ["encoding", "size"])
def test_skipped_tf_in_one_repository_blocks_history_and_cache(tmp_path, reason):
    config = tmp_path / "workspace.yml"
    config.write_text("repositories:\n- {id: app, path: app}\n- {id: ops, path: ops}\n")
    for name in ("app", "ops"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.tf").write_text('resource "aws_instance" "web" {}')
    # An independent root disappears from discovery while both repositories
    # still have valid resources. The untouched repository can be reused.
    file = tmp_path / "ops/storage/main.tf"
    file.parent.mkdir()
    valid = 'resource "aws_s3_bucket" "store" {}'
    file.write_text(valid)
    state = {"reused": 0, "analysed": 0}
    token = jobs.current.set((state, OrderedDict(), SimpleNamespace(check=lambda: None)))
    try:
        before = analyze_project(tmp_path, config)
        assert len(before["nodes"]) == 3
        assert not before["metadata"].get("partial")
        file.write_bytes(b"\xff" if reason == "encoding" else b" " * (MAX_FILE_BYTES + 1))
        for _ in range(2):
            result = analyze_project(tmp_path, config)
            assert result["metadata"].get("partial")
            assert len(result["nodes"]) == 2
            assert any(
                d.get("repository") == "ops" and d.get("scope") == "storage/main.tf"
                for d in result["diagnostics"]
            )
        assert state["reused"] == 2
        assert state["analysed"] == 4
        # The persisted graph must remain partial even without a separate
        # database flag. Neither direction should produce resource changes.
        incomplete = history.decode(history.encode(result), 0)
        for old, new in ((before, incomplete), (incomplete, before)):
            with pytest.raises(HTTPException) as blocked:
                compare(old, new)
            assert blocked.value.status_code == 409
            diff = difference(snapshot(old, "base", 1), snapshot(new, "head", 1), "base")
            assert diff["status"] == "partial"

        file.write_text(valid)
        restored = analyze_project(tmp_path, config)
        assert not restored["metadata"].get("partial")
        assert compare(before, restored) == []
        file.unlink()
        removed = analyze_project(tmp_path, config)
        assert not removed["metadata"].get("partial")
        (change,) = compare(before, removed)
        assert change["status"] == "removed" and change["key"][0] == "resource"
    finally:
        jobs.current.reset(token)


def test_cached_repository_losing_its_only_input_retains_the_read_error(tmp_path, monkeypatch):
    config = tmp_path / "workspace.yml"
    config.write_text("repositories:\n- {id: app, path: app}\n- {id: ops, path: ops}\n")
    for name in ("app", "ops"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.tf").write_text('resource "aws_s3_bucket" "store" {}')
    unavailable = tmp_path / "ops/main.tf"
    original = Path.open

    def denied(path, *args, **kwargs):
        if path == unavailable:
            raise PermissionError("NEVER_RETAIN")
        return original(path, *args, **kwargs)

    state = {"reused": 0, "analysed": 0}
    token = jobs.current.set((state, OrderedDict(), SimpleNamespace(check=lambda: None)))
    try:
        before = analyze_project(tmp_path, config)
        # Both the cache fingerprint and the analyzer encounter the read error.
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", denied)
            partial = analyze_project(tmp_path, config)
        assert state["reused"] == 1
        assert len(partial["nodes"]) == 1 and partial["metadata"]["partial"]
        assert any(
            d.get("repository") == "ops"
            and d.get("scope") == "main.tf"
            and d.get("reason") == "read_error"
            for d in partial["diagnostics"]
        )
        assert "NEVER_RETAIN" not in history.encode(partial)
        assert compare(before, analyze_project(tmp_path, config)) == []
    finally:
        jobs.current.reset(token)
