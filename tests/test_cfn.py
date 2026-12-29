import json

import pytest

from archscope.cfn import local_template
from archscope.cli import analyze_project
from archscope.discover import discover


def test_nested_s3_and_region(tmp_path):
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("roots: [{id: site,kind: cfn,path: root.yaml,region: us-east-1}]")
    (tmp_path / "root.yaml").write_text("""Parameters:
  Enable: {Type: String, Default: true, AllowedValues: [true,false]}
  Hidden: {Type: String, NoEcho: true}
Mappings:
  Flags:
    us-east-1: {Value: live}
    ap-northeast-1: {Value: disabled}
Conditions:
  Enabled: !And [!Equals [true, !Ref Enable], !Equals [live, !FindInMap [Flags,!Ref 'AWS::Region',Value]]]
Resources:
  Child:
    Type: AWS::CloudFormation::Stack
    Condition: Enabled
    Properties:
      TemplateURL: https://example.s3.us-east-1.amazonaws.com/demo/child.yaml
""")
    (tmp_path / "child.yaml").write_text("""Resources:
  FileSystem: {Type: 'AWS::EFS::FileSystem'}
  Host:
    Type: AWS::EC2::Instance
    Properties:
      UserData:
        Fn::Base64: !Sub |
          #!/bin/sh
          mount -t nfs4 ${FileSystem}.efs.local:/ /data
          echo DO_NOT_STORE
""")
    assert [x["path"] for x in discover(tmp_path)["roots"]] == ["root.yaml"]
    g = analyze_project(tmp_path, cfg)
    (key,) = g["cfn"]
    assert "Hidden" not in g["cfn"][key]["fields"]
    assert "DO_NOT_STORE" not in json.dumps(g)
    assert len(g["nodes"]) == 3
    assert any(x["kind"] == "BOOTSTRAP" and x["status"] == "conditional" for x in g["edges"])
    for override in ({"region": "ap-northeast-1"}, {"parameters": {"Enable": "false"}}):
        off = analyze_project(tmp_path, cfg, cfn_inputs={key: override})
        assert len(off["nodes"]) == 1 and not off["nested_templates"]
    for invalid in ({"Hidden": "blocked"}, {"Enable": "bad"}):
        with pytest.raises(ValueError):
            analyze_project(tmp_path, cfg, cfn_inputs={key: {"parameters": invalid}})


def test_stack_names_belong_to_each_template_instance(tmp_path):
    cfg = tmp_path / "roots.yaml"
    cfg.write_text("roots: [{id: infra, kind: cfn, path: root.yaml, stack_name: base}]")
    (tmp_path / "root.yaml").write_text("""Resources:
  East:
    Type: AWS::CloudFormation::Stack
    Properties: {TemplateURL: child.yaml}
  West:
    Type: AWS::CloudFormation::Stack
    Properties: {TemplateURL: child.yaml}
""")
    (tmp_path / "child.yaml").write_text("""Parameters:
  Label: {Type: String, Default: example}
Resources:
  Queue: {Type: 'AWS::SQS::Queue'}
""")
    initial = analyze_project(tmp_path, cfg)["cfn"]
    (key,) = initial
    assert initial[key]["stack_name"] == "base"
    assert all("stack_name" not in child for child in initial[key]["children"].values())
    east, west = key + "/East", key + "/West"
    inputs = {
        key: {"stack_name": "Base-2"},
        east: {
            "stack_name": "Queue-East",
            "account_id": "123456789012",
            "parameters": {"Label": "private-value"},
        },
    }
    schema = analyze_project(tmp_path, cfg, cfn_inputs=inputs)["cfn"]
    assert schema[key]["stack_name"] == "Base-2"
    children = schema[key]["children"]
    assert children[east]["file"] == children[west]["file"] == "child.yaml"
    assert children[east]["stack_name"] == "Queue-East"
    assert "stack_name" not in children[west]
    assert "private-value" not in json.dumps(schema)
    assert "123456789012" not in json.dumps(schema)
    for instance in (key, east):
        with pytest.raises(ValueError, match="stack_name"):
            analyze_project(tmp_path, cfg, cfn_inputs={instance: {"stack_name": "bad/name"}})


def test_ambiguous(tmp_path):
    sub = tmp_path / "nested"
    sub.mkdir()
    for folder in (tmp_path, sub):
        (folder / "app.yaml").touch()
    for url in (
        "https://s3.amazonaws.com/bucket/app.yaml",
        "https://example.org/app.yaml",
        "s3://bucket/../app.yaml",
        "https://s3.amazonaws.com/path/app.yaml?credential=test",
    ):
        assert local_template(tmp_path, sub, url) is None


def test_dynamic_mapping(tmp_path):
    (tmp_path / "app.yaml").write_text("""Parameters:
  Location: {Type: String, Default: 'https://s3.amazonaws.com/bucket'}
Resources:
  Child:
    Type: AWS::CloudFormation::Stack
    Properties:
      TemplateURL: !Sub '${Location}/other.yaml'
""")
    (tmp_path / "other.yaml").write_text("Resources: {Queue: {Type: 'AWS::SQS::Queue'}}")
    g = analyze_project(tmp_path, None)
    assert len(g["nodes"]) == 2
    assert list(g["nested_templates"].values()) == ["other.yaml"]


def test_cfn_init_unique_ssm(tmp_path):
    cfg = tmp_path / "roots.yaml"
    cfg.write_text("roots: [{id: demo, kind: cfn, path: site.yaml, stack_name: example}]")
    template = tmp_path / "site.yaml"
    template.write_text("""Resources:
  Marker:
    Type: AWS::SSM::Parameter
    Properties: {Name: !Sub '/site/${AWS::StackName}/ready', Type: String, Value: pending}
  App:
    Type: AWS::EC2::Instance
    Metadata:
      AWS::CloudFormation::Init:
        config:
          commands:
            get:
              command: aws ssm get-parameter --name /site/example/ready
    Properties:
      UserData: {Fn::Base64: 'cfn-init --resource App'}
""")
    graph = analyze_project(tmp_path, cfg)
    assert [e["operation"] for e in graph["edges"] if e["kind"] == "BOOTSTRAP"] == ["SSM"]
    with template.open("a") as f:
        f.write(
            "  Duplicate:\n    Type: AWS::SSM::Parameter\n    Properties: {Name: /site/example/ready, Type: String, Value: pending}\n"
        )
    assert not any(e["kind"] == "BOOTSTRAP" for e in analyze_project(tmp_path, cfg)["edges"])


def test_empty_override_and_dynamic_configuration(tmp_path):
    path = tmp_path / "root.yaml"
    path.write_text("""Parameters:
  Site: {Type: String, Default: live}
Conditions:
  UseSite: !Equals [!Ref Site, live]
Resources:
  Config:
    Type: AWS::SSM::Parameter
    Properties: {Name: /site/flag, Type: String, Value: disabled}
  Credentials:
    Type: AWS::SecretsManager::Secret
    Properties: {Name: site-key}
  Active:
    Type: AWS::S3::Bucket
    Condition: UseSite
  App:
    Type: AWS::Lambda::Function
    Properties:
      Environment:
        Variables:
          Site: '{{resolve:ssm:/site/flag:1}}'
          Key: '{{resolve:secretsmanager:site-key:SecretString:field}}'
          Unknown: '{{resolve:ssm:/other}}'
""")
    result = analyze_project(tmp_path, None)
    refs = [e for e in result["edges"] if e["kind"] == "CONFIG_REFERENCE"]
    assert sorted(e["operation"] for e in refs) == ["SSM", "SecretsManager"]
    assert all(e["status"] == "conditional" for e in refs)
    (key,) = result["cfn"]
    off = analyze_project(tmp_path, None, cfn_inputs={key: {"parameters": {"Site": ""}}})
    assert next(n["state"] for n in off["nodes"].values() if n["logical_id"] == "Active") == "false"
    with path.open("a") as f:
        f.write(
            "  Another:\n    Type: AWS::SSM::Parameter\n    Properties: {Name: /site/flag, Type: String, Value: enabled}\n"
        )
    assert [
        e["operation"]
        for e in analyze_project(tmp_path, None)["edges"]
        if e["kind"] == "CONFIG_REFERENCE"
    ] == ["SecretsManager"]
