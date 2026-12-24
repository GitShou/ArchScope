from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from fastapi import HTTPException

from archscope.cli import analyze_project
from archscope.cloud import Options, execute


def test_mixed():
    base = Path(__file__).parents[1] / "examples/multi"
    data = analyze_project(base, base / "project.yaml", preview=True)
    assert len(data["nodes"]) == 5
    assert set(data["metadata"]["input_formats"].values()) == {"cloudformation", "terraform"}
    assert data["code_operations"][0]["source"]["file"] == "orders/create_order.py"
    assert data["code_operations"][0]["reference"] in data["references"]


def test_same_names(tmp_path):
    cfg = tmp_path / "project.yaml"
    repos = []
    for name in ("one", "two"):
        d = tmp_path / name
        d.mkdir()
        (d / "template.yaml").write_text("Resources:\n  Web:\n    Type: AWS::EC2::Instance")
        repos.append({"id": name, "path": name})

    def run():
        cfg.write_text(yaml.safe_dump({"repositories": repos}))
        return analyze_project(tmp_path, cfg)

    data = run()
    assert len(data["nodes"]) == 2
    repos.reverse()
    assert data == run()
    repos.append({"id": "bad", "path": ".."})
    with pytest.raises(ValueError):
        run()


@pytest.mark.parametrize("other", ["empty", "broken", "pipeline"])
def test_workspace_isolates_missing_or_broken_auto_roots(tmp_path, other):
    good = tmp_path / "good"
    second = tmp_path / "other"
    good.mkdir()
    second.mkdir()
    (good / "stack.yaml").write_text("Resources: {Store: {Type: 'AWS::S3::Bucket'}}")
    (second / "README.md").write_text("notes")
    if other == "broken":
        (second / "invalid.yaml").write_text("Resources: {Error: {Type: AWS::S3::Bucket")
    if other == "pipeline":
        (second / "Dockerfile").write_text("FROM alpine AS build\n")
    config = tmp_path / "project.yaml"
    config.write_text("repositories: [{id: good, path: good}, {id: other, path: other}]")
    data = analyze_project(tmp_path, config)
    assert "Store" in {n["logical_id"] for n in data["nodes"].values()}
    if other == "pipeline":
        assert len(data["nodes"]) == 2
        assert not data["metadata"].get("partial")
    else:
        assert data["metadata"].get("partial")
        assert len(data["nodes"]) == 1
        code = "REPOSITORY_EMPTY" if other == "empty" else "REPOSITORY_SKIPPED"
        assert any(d["scope"] == "other" and d["code"] == code for d in data["diagnostics"])


def test_all_empty_and_invalid_explicit_roots_are_distinct(tmp_path):
    from archscope.workspace import NoAnalysisTargets

    for name in ["good", "empty"]:
        (tmp_path / name).mkdir()
    config = tmp_path / "project.yaml"
    repos = [{"id": name, "path": name} for name in ("good", "empty")]
    config.write_text(yaml.safe_dump({"repositories": repos}))
    with pytest.raises(NoAnalysisTargets):
        analyze_project(tmp_path, config)
    (tmp_path / "good" / "stack.yml").write_text("Resources: {X: {Type: 'AWS::S3::Bucket'}}")
    for invalid in [[], "wrong", [{"id": "app", "kind": "cfn", "path": "absent.yaml"}]]:
        repos[1]["roots"] = invalid
        config.write_text(yaml.safe_dump({"repositories": repos}))
        with pytest.raises(ValueError) as error:
            analyze_project(tmp_path, config)
        assert not isinstance(error.value, NoAnalysisTargets)


def test_multi_cloud(monkeypatch):
    targets = [
        {"account": digit * 12, "region": region, "mapping": {"server": "i-1"}}
        for digit in "12"
        for region in ("ap-northeast-1", "us-east-1")
    ]
    options = Options(mode="verify", **targets[0], additional=targets[1:], limit=40)
    options.check()
    kind = "AWS::EC2::Instance"
    data = {
        "nodes": {"server": {"type": kind, "expected": {"InstanceType": "t3.large"}}},
        "diagnostics": [],
    }
    snap = {
        "coverage": {kind: "complete"},
        "items": [{"type": kind, "id": "i-1", "properties": {"InstanceType": "t3.small"}}],
        "calls": 10,
    }
    mock = Mock(side_effect=[snap, ValueError(), snap, snap])
    monkeypatch.setattr("archscope.cloud.collect", mock)
    execute(data, options, None)
    assert [c.args[3] for c in mock.call_args_list] == [10] * 4
    assert len(data["targets"]) == 4
    assert data["targets"][1]["error"] == "ValueError"
    assert data["targets"][3]["comparison"][0]["status"] == "changed"
    assert len(data["diagnostics"]) == 1
    with pytest.raises(HTTPException):
        Options(mode="inventory", **targets[0], additional=[targets[0]]).check()
