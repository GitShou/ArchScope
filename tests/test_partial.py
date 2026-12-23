import json

from archscope.cli import main


def test_partial(tmp_path):
    (tmp_path / "bad.yml").write_text("Resources: [broken")
    (tmp_path / "good.yml").write_text("Resources:\n  Store:\n    Type: AWS::S3::Bucket")
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "roots:\n  - {id: good, kind: cfn, path: good.yml}\n  - {id: bad, kind: cfn, path: bad.yml}"
    )
    args = [
        "generate",
        "--repo",
        str(tmp_path),
        "--output",
        str(tmp_path),
        "--config",
        str(cfg),
        "--fail-on-warning",
    ]
    assert main(args) == 3
    output = tmp_path / "architecture.json"
    before = output.read_bytes()
    data = json.loads(before)
    assert len(data["nodes"]) == 1 and data["metadata"]["partial"]
    assert any(x["code"] == "ROOT_SKIPPED" for x in data["diagnostics"])
    (tmp_path / "good.yml").write_text("Resources: [broken")
    assert main(args) == 1
    assert output.read_bytes() == before
