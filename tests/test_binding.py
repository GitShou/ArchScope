import json
import shutil
from pathlib import Path

import pytest

from archscope.cli import analyze_project


@pytest.mark.parametrize("kind,path", [("cfn", "orders.yaml"), ("terraform", "tf")])
def test_write(tmp_path, kind, path):
    repo = tmp_path / "orders"
    shutil.copytree(Path(__file__).parents[1] / "examples/orders", repo)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"roots: [{{id: app, kind: {kind}, path: {path}}}]")
    result = analyze_project(repo, cfg)
    ops = result["code_operations"]
    assert len(ops) == 1
    op = ops[0]
    assert op["operation"] == "PutItem"
    assert result["nodes"][op["from"]]["type"] == "AWS::Lambda::Function"
    assert result["nodes"][op["to"]]["type"] == "AWS::DynamoDB::Table"
    assert op["reference"] in result["references"]
    assert "TABLE_NAME" not in json.dumps(result)
    file = repo / "create_order.py"
    original = file.read_text()
    for replacement in [
        "pass",
        "table = other; table.put_item(Item=event)",
        "return; table.put_item(Item=event)",
    ]:
        file.write_text(original.replace("table.put_item(Item=event)", replacement))
        assert not analyze_project(repo, cfg)["code_operations"]
