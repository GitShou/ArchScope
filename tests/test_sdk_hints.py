import json

import pytest

from archscope.assist import prepare
from archscope.cli import analyze_project
from archscope.investigate import inspect_source


@pytest.mark.parametrize(
    "ext,body",
    [
        ("php", "<?php function handler(){return $db->putItem(['TableName'=>'PRIVATE']);}"),
        ("js", "export const handler=async()=>db.putItem({TableName:'PRIVATE'});"),
        (
            "ts",
            "export function handler():void{db.send(new PutItemCommand({TableName:'PRIVATE'}));}",
        ),
    ],
)
def test_anonymous(tmp_path, ext, body):
    (tmp_path / "app.yaml").write_text("""Resources:
  Data: {Type: 'AWS::DynamoDB::Table'}
  App:
    Type: AWS::Lambda::Function
    Properties:
      Handler: app.handler
      Environment:
        Variables: {DEST: !Ref Data}
""")
    file = tmp_path / ("app." + ext)
    file.write_text(body)
    data = analyze_project(tmp_path, None, preview=True)
    (row,) = data["candidates"]
    assert inspect_source(tmp_path, row) == {
        "operation": "PutItem",
        "arguments": 1,
        "explicit_destination": True,
    }
    assert "PRIVATE" not in json.dumps(prepare([row]))
    file.write_text(body.replace("handler", "other"))
    with pytest.raises(ValueError):
        inspect_source(tmp_path, row)
    assert not analyze_project(tmp_path, None, preview=True)["candidates"]


def test_relation_review_is_local_and_opt_in(tmp_path):
    from archscope.assist import with_review

    path = tmp_path / "test.php"
    path.write_text("<?php wp_remote_get($unknown);")
    initial = analyze_project(tmp_path, None, preview=True)
    assert not initial["candidates"]
    enriched = with_review(initial, tmp_path)
    (row,) = enriched["candidates"]
    assert prepare([row])[0]["operation"] == "DynamicHTTP"
    assert inspect_source(tmp_path, row)["source_unchanged"]
    assert not initial["candidates"]
    path.write_text("<?php")
    with pytest.raises(ValueError):
        inspect_source(tmp_path, row)


@pytest.mark.parametrize(
    ("path", "op"),
    [
        ("main.tf", "TerraformReference"),
        ("nested.tf.json", "TerraformReference"),
        ("stack.yaml", "StackReference"),
    ],
)
def test_review_reference_origin(path, op):
    from archscope.assist import review_rows

    ref = {
        "resolved_target_ids": ["b"],
        "source_entity": "a",
        "source": {"template": path, "line": 1},
    }
    graph = {
        "nodes": {"a": {"id": "a"}, "b": {"id": "b"}},
        "references": {"r": ref},
        "edges": [
            {
                "id": "e",
                "source_id": "a",
                "target_id": "b",
                "kind": "DEPENDENCY",
                "status": "conditional",
                "reference": "r",
            }
        ],
    }
    (row,) = review_rows(graph)
    assert row["operation"] == op
    ref["resolved_target_ids"].append("c")
    assert not list(review_rows(graph))


def test_cfn_review_evidence_chain():
    from archscope.assist import review_rows

    ref = {
        "source_entity": "a",
        "resolved_target_ids": ["b"],
        "source": {"template": "root.yaml", "line": 19},
    }
    evidence = {"entity_id": "a", "reference_ids": ["ref"]}
    edge = {
        "id": "e",
        "kind": "DEPENDENCY",
        "status": "conditional",
        "rule_id": "cloudformation.reference",
        "source_id": "a",
        "target_id": "b",
        "evidence_ids": ["key"],
    }
    graph = {
        "nodes": {"a": {"id": "a"}, "b": {"id": "b"}},
        "edges": [edge],
        "evidence": {"key": evidence},
        "references": {"ref": ref},
    }
    (row,) = review_rows(graph)
    assert row["operation"] == "StackReference" and row["line"] == 19
    ref.update(direct_target_id="b", resolved_target_ids=["child"])
    assert not list(review_rows(graph))
    graph["nodes"]["b"]["type"] = "AWS::CloudFormation::Stack"
    (row,) = review_rows(graph)
    assert row["to"] == "b"
    ref["resolved_target_ids"].append("alternate")
    assert not list(review_rows(graph))
    ref["resolved_target_ids"] = ["b"]
    evidence["entity_id"] = "other"
    assert not list(review_rows(graph))
