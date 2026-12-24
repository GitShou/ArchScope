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


def test_confirmed_and_suggested_calls_share_one_reference_scan(tmp_path):
    from types import SimpleNamespace

    from archscope.adapters import environment_references, operations
    from archscope.assist import candidates

    class References(dict):
        scans = 0

        def values(self):
            self.scans += 1
            return super().values()

    (tmp_path / "app.py").write_text("""import boto3, os
def handler(event, context):
    client = boto3.client("s3")
    client.put_object(Bucket=os.environ["DEST"])
    custom.get_object(Bucket="unknown")
""")
    refs = References()
    bucket = SimpleNamespace(id="store", type="AWS::S3::Bucket", condition_state="true")
    resources = {"store": bucket}
    for i in range(12):
        key = str(i)
        resources[key] = SimpleNamespace(
            id=key,
            type="AWS::Lambda::Function",
            condition_state="true",
            evaluated_properties=SimpleNamespace(
                property=lambda _: SimpleNamespace(value="app.handler")
            ),
        )
        refs[key] = SimpleNamespace(
            source_entity=key,
            id=key,
            kind="REF",
            path=("Environment", "Variables", "DEST"),
            status="resolved" if i != 0 else "unresolved",
            resolved_target_ids=["store"],
            attribute="Arn" if i == 1 else None,
        )
    graph = SimpleNamespace(resources=resources, references=refs)
    index = environment_references(graph)
    confirmed = list(operations(tmp_path, graph, index))
    proposed = list(candidates(tmp_path, graph, confirmed, index))
    assert refs.scans == 1
    assert {row["from"] for row in confirmed} == {str(i) for i in range(2, 12)}
    assert {row["from"] for row in proposed if row["operation"] == "GetObject"} == {
        str(i) for i in range(1, 12)
    }
    assert [row["from"] for row in proposed if row["operation"] == "PutObject"] == ["1"]
