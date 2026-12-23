import json
from pathlib import Path

from archscope.cli import main
from archscope.discover import discover


def test_find(tmp_path):
    (tmp_path / "main.tf").write_text('module "child" { source = "./nested" }')
    for name in ["nested", "node_modules"]:
        folder = tmp_path / name
        folder.mkdir()
        (folder / "main.tf").write_text('resource "aws_instance" "x" {}')
    (tmp_path / "template.yaml").write_text("name: test")
    assert [x["path"] for x in discover(tmp_path)["roots"]] == ["."]


def test_demo(tmp_path):
    examples = Path(__file__).parents[1] / "examples"
    repo = examples / "orders"
    args = ["generate", "--repo", str(repo), "--output", str(tmp_path)]
    assert main(args) == 0
    path = tmp_path / "architecture.json"
    assert len(json.loads(path.read_text(encoding="utf8"))["nodes"]) == 7
    assert (
        main(
            args
            + [
                "--config",
                str(repo / "architecture.yaml"),
                "--snapshot",
                str(examples / "demo/snapshot.json"),
                "--mapping",
                str(examples / "demo/mapping.json"),
                "--fail-on-warning",
            ]
        )
        == 3
    )
    data = json.loads(path.read_text(encoding="utf8"))
    assert {x["status"] for x in data["comparison"]} == {"unknown", "changed", "present"}
