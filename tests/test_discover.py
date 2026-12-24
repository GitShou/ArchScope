import json
from pathlib import Path

import pytest

from archscope.cli import analyze_project, main
from archscope.discover import discover

STACK = "AWS::CloudFormation::Stack"
CHILD = "https://example.s3.amazonaws.com/demo/child.yaml"


def write_child(base):
    (base / "child.yaml").write_text("Resources: {Store: {Type: 'AWS::S3::Bucket'}}")


@pytest.mark.parametrize(
    "filename,body",
    [
        (
            "parent.json",
            json.dumps(
                {
                    "Description": "sample",
                    "Resources": {"X": {"Type": STACK, "Properties": {"TemplateURL": CHILD}}},
                }
            ),
        ),
        (
            "parent.json",
            json.dumps(
                {
                    "Description": "sample",
                    "Resources": {"X": {"Type": STACK, "Properties": {"TemplateURL": CHILD}}},
                },
                indent=2,
            ),
        ),
        (
            "parent.yml",
            f"Resources:\n  X:\n    Type: {STACK}\n    Properties:\n      TemplateURL: {CHILD}",
        ),
        (
            "parent.yml",
            f"Resources: {{X: {{Type: '{STACK}', Properties: {{TemplateURL: '{CHILD}'}}}}}}",
        ),
        (
            "parent.yml",
            """Parameters:
  Location: {Type: String, Default: 'https://example.s3.amazonaws.com'}
Resources:
  X:
    Type: AWS::CloudFormation::Stack
    Properties: {TemplateURL: !Sub '${Location}/child.yaml'}""",
        ),
    ],
)
def test_nested_matches_explicit_parent(tmp_path, filename, body):
    write_child(tmp_path)
    (tmp_path / filename).write_text(body)
    roots = discover(tmp_path)["roots"]
    assert [root["path"] for root in roots] == [filename]
    auto = analyze_project(tmp_path, None)
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"roots": roots}))
    explicit = analyze_project(tmp_path, cfg)
    assert auto["nodes"] == explicit["nodes"]
    assert sorted(n["logical_id"] for n in auto["nodes"].values()) == ["Store", "X"]


def test_nested_siblings_keep_both_instances(tmp_path):
    write_child(tmp_path)
    (tmp_path / "main.yaml").write_text(
        "Resources:\n"
        + "".join(
            f"  {name}: {{Type: '{STACK}', Properties: {{TemplateURL: 'child.yaml'}}}}\n"
            for name in ("Left", "Right")
        )
    )
    data = analyze_project(tmp_path, None)
    parents = [
        n["stack_id"].split("/")[-1] for n in data["nodes"].values() if n["logical_id"] == "Store"
    ]
    assert sorted(parents) == ["Left", "Right"]


@pytest.mark.parametrize(
    "expression",
    [
        "!Join ['', ['https://example.s3.amazonaws.com/', 'child.yaml']]",
        "!Sub 'https://${Bucket}.s3.amazonaws.com/child.yaml'",
        "!Sub ['${Prefix}/child.yaml', {Prefix: 'https://example.s3.amazonaws.com'}]",
    ],
)
def test_resolved_dynamic_urls_do_not_duplicate_children(tmp_path, expression):
    write_child(tmp_path)
    (tmp_path / "parent.yaml").write_text(
        "Parameters:\n  Bucket: {Type: String, Default: example}\nResources:\n"
        + "".join(
            f"  {name}:\n    Type: {STACK}\n    Properties:\n      TemplateURL: {expression}\n"
            for name in ("Left", "Right")
        )
    )
    auto = analyze_project(tmp_path, None)
    assert sorted(n["logical_id"] for n in auto["nodes"].values()) == [
        "Left",
        "Right",
        "Store",
        "Store",
    ]
    config = tmp_path / "roots.yml"
    config.write_text(
        "roots:\n- {id: parent, kind: cfn, path: parent.yaml}\n"
        "- {id: independent, kind: cfn, path: child.yaml}\n"
    )
    explicit = analyze_project(tmp_path, config)
    assert sum(n["logical_id"] == "Store" for n in explicit["nodes"].values()) == 3


@pytest.mark.parametrize("workspace", [False, True])
def test_effective_parameters_choose_nested_root(tmp_path, workspace):
    config = None
    base = tmp_path
    if workspace:
        config = tmp_path / "project.yaml"
        config.write_text(
            "project: product\nenvironment: prod\nrepositories: [{id: app, path: repo}]"
        )
        base = tmp_path / "repo"
        base.mkdir()
    for folder, name in (("a", "First"), ("b", "Second")):
        (base / folder).mkdir()
        (base / folder / "child.yaml").write_text(
            f"Resources: {{{name}: {{Type: 'AWS::S3::Bucket'}}}}"
        )
    (base / "parent.yaml").write_text("""Parameters:
  Location: {Type: String, Default: 'https://example.s3.amazonaws.com/a'}
Resources:
  Nested:
    Type: AWS::CloudFormation::Stack
    Properties:
      TemplateURL: !Sub '${Location}/child.yaml'
""")
    initial = analyze_project(tmp_path, config)
    parent = next(k for k, v in initial["cfn"].items() if v["file"] == "parent.yaml")
    override = {parent: {"parameters": {"Location": "https://example.s3.amazonaws.com/b"}}}
    changed = analyze_project(tmp_path, config, cfn_inputs=override)
    for graph, nested in ((initial, "First"), (changed, "Second")):
        assert sorted(n["logical_id"] for n in graph["nodes"].values()) == [
            "First",
            "Nested",
            "Second",
        ]
        assert graph["nodes"][f"{parent}/Nested#{nested}"]["logical_id"] == nested


@pytest.mark.parametrize("broken", [False, True])
def test_nested_template_imported_from_another_stack(tmp_path, broken):
    write_child(tmp_path)
    (tmp_path / "parent.yaml").write_text(
        f"Resources:\n  Nested:\n    Type: {STACK}\n    Properties:\n"
        "      TemplateURL: !ImportValue TemplateLocation\n"
    )
    (tmp_path / "shared.yaml").write_text(
        "Resources: {Queue: {Type: 'AWS::SQS::Queue'}}\nOutputs:\n"
        f"  Location:\n    Value: {CHILD}\n    Export: {{Name: TemplateLocation}}\n"
    )
    if broken:
        (tmp_path / "bad.yaml").write_text(
            "Resources: {Bad: {Type: AWS::S3::Bucket}}\nOutputs: {Export: ["
        )
    initial = analyze_project(tmp_path, None)
    overrides = {
        k: {"region": "ap-northeast-1", "account_id": "123456789012"} for k in initial["cfn"]
    }
    data = analyze_project(tmp_path, None, cfn_inputs=overrides)
    assert sorted(n["logical_id"] for n in data["nodes"].values()) == ["Nested", "Queue", "Store"]
    assert bool(data["metadata"].get("partial")) == broken


def test_passed_parameters_take_precedence_over_child_defaults(tmp_path):
    (tmp_path / "parent.yaml").write_text(
        f"Resources:\n  Child:\n    Type: {STACK}\n    Properties:\n"
        "      TemplateURL: child.yaml\n      Parameters: {File: used.yaml}\n"
    )
    (tmp_path / "child.yaml").write_text(
        "Parameters: {File: {Type: String, Default: other.yaml}}\n"
        f"Resources:\n  Nested:\n    Type: {STACK}\n    Properties:\n"
        "      TemplateURL: !Ref File\n"
    )
    for name in ("used", "other"):
        (tmp_path / f"{name}.yaml").write_text(
            f"Resources: {{{name}: {{Type: 'AWS::S3::Bucket'}}}}"
        )
    data = analyze_project(tmp_path, None)
    assert sorted(n["logical_id"] for n in data["nodes"].values()) == [
        "Child",
        "Nested",
        "other",
        "used",
    ]


@pytest.mark.parametrize("url", ["child.yaml", CHILD, "!Sub '${Prefix}/child.yaml'"])
@pytest.mark.parametrize("condition", ["", "    Condition: Disabled\n"])
def test_inactive_child_is_not_a_live_independent_root(tmp_path, url, condition):
    (tmp_path / "child.yaml").write_text(
        "Conditions: {Disabled: !Equals [a, b]}\n"
        f"Resources:\n  Grandchild:\n    Type: {STACK}\n{condition}    Properties:\n"
        "      TemplateURL: grandchild.yaml\n"
    )
    (tmp_path / "grandchild.yaml").write_text("Resources: {Store: {Type: 'AWS::S3::Bucket'}}")
    (tmp_path / "parent.yaml").write_text(
        "Parameters: {Prefix: {Type: String, Default: 'https://example.s3.amazonaws.com'}}\n"
        "Conditions: {Disabled: !Equals [a, b]}\n"
        f"Resources:\n  Nested:\n    Type: {STACK}\n    Condition: Disabled\n"
        f"    Properties:\n      TemplateURL: {url}\n"
    )
    graph = analyze_project(tmp_path, None)
    assert [(n["logical_id"], n["state"]) for n in graph["nodes"].values()] == [("Nested", "false")]


def test_unrelated_template_url_does_not_hide_a_root(tmp_path):
    write_child(tmp_path)
    (tmp_path / "main.yaml").write_text(
        "Resources:\n  X:\n    Type: AWS::S3::Bucket\n    Metadata:\n      TemplateURL: child.yaml\n"
    )
    assert [r["path"] for r in discover(tmp_path)["roots"]] == ["child.yaml", "main.yaml"]


@pytest.mark.parametrize(
    "extra",
    [
        '# source = "./module"',
        '// source = "./module"',
        '/* source = "./module" */',
        'locals { source = "./module" }',
        'resource "aws_instance" "x" { source = "./module" }',
    ],
)
def test_only_module_sources_suppress_terraform_roots(tmp_path, extra):
    module = tmp_path / "module"
    module.mkdir()
    (module / "main.tf").write_text('resource "aws_s3_bucket" "child" {}')
    parent = tmp_path / "main.tf"
    body = 'resource "aws_s3_bucket" "root" {}\n'
    parent.write_text(body)
    expected = discover(tmp_path)["roots"]
    assert [r["path"] for r in expected] == [".", "module"]
    parent.write_text(body + extra)
    assert discover(tmp_path)["roots"] == expected
    assert {"aws_s3_bucket.child", "aws_s3_bucket.root"} <= {
        n["logical_id"] for n in analyze_project(tmp_path, None)["nodes"].values()
    }


def test_broken_module_keeps_independent_root_and_diagnostic(tmp_path):
    (tmp_path / "main.tf").write_text('module "child" { source = "./module"')
    module = tmp_path / "module"
    module.mkdir()
    (module / "main.tf").write_text('resource "aws_s3_bucket" "child" {}')
    data = analyze_project(tmp_path, None)
    assert [n["logical_id"] for n in data["nodes"].values()] == ["aws_s3_bucket.child"]
    assert any(d["code"] == "ROOT_SKIPPED" for d in data["diagnostics"])


def test_module_after_inline_comment_keeps_its_parent(tmp_path):
    (tmp_path / "main.tf").write_text('/* deploy */ module "m" { source = "./child" }')
    child = tmp_path / "child"
    child.mkdir()
    (child / "main.tf").write_text('resource "aws_s3_bucket" "store" {}')
    assert [r["path"] for r in discover(tmp_path)["roots"]] == ["."]
    assert len(analyze_project(tmp_path, None)["nodes"]) == 1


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
