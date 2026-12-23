import json
from pathlib import Path

import pytest
import yaml

from archscope.cli import main

base = Path(__file__).parents[1] / "examples/orders"


@pytest.mark.parametrize("roots,count", [([0], 3), ([1], 2), ([0, 1], 5), ([1, 0], 5)])
def test_generate(tmp_path, roots, count):
    cfg = yaml.safe_load((base / "architecture.yaml").read_text())
    cfg["roots"] = [cfg["roots"][i] for i in roots]
    path = tmp_path / "cfg.yaml"
    path.write_text(yaml.safe_dump(cfg))
    args = ["generate", "--config", str(path), "--repo", str(base), "--output", str(tmp_path)]
    assert main(args) == 0
    result = tmp_path / "architecture.json"
    data = json.loads(result.read_text(encoding="utf-8"))
    assert len(data["nodes"]) == count
    assert data["references"]
    assert "ami-demo" not in result.read_text(encoding="utf-8")
    before = result.read_bytes()
    assert main(args) == 0
    assert result.read_bytes() == before


@pytest.mark.parametrize(
    "extra",
    [
        "{id: network, kind: terraform, path: tf}",
        "{id: bad, kind: terraform, path: ..}",
        "{id: dup, kind: cfn, path: network.yaml}",
    ],
)
def test_reject(tmp_path, extra):
    config = tmp_path / "config.yaml"
    config.write_text("roots:\n  - {id: network, kind: cfn, path: network.yaml}\n  - " + extra)
    assert (
        main(["generate", "--config", str(config), "--repo", str(base), "--output", str(tmp_path)])
        == 2
    )
    assert not (tmp_path / "architecture.json").exists()


def test_no_overwrite(tmp_path):
    output = tmp_path / "architecture.json"
    output.write_text("{}")
    assert (
        main(
            [
                "generate",
                "--config",
                str(base / "architecture.yaml"),
                "--repo",
                str(base),
                "--output",
                str(tmp_path),
            ]
        )
        == 2
    )
    assert output.read_text() == "{}"
