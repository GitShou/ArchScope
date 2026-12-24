"""Local CloudFormation only. No AWS credentials, template downloads or script execution."""

import json
from unittest.mock import Mock

import pytest

from archscope.analysis import analyze_project


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("AWS")))


def logical(graph, name):
    return next(node for node in graph["nodes"].values() if node["logical_id"] == name)


@pytest.mark.parametrize("mode,expected", [("prod", "blue"), ("dev", "green"), (None, None)])
def test_conditional_sub_join_and_split(tmp_path, mode, expected):
    (tmp_path / "main.yml").write_text("""Parameters:
  Stage: {Type: String}
  Colors: {Type: String, Default: 'blue,green'}
Conditions:
  IsProd: !Equals [!Ref Stage, prod]
  Enabled: !Or [!Equals [x, y], !Condition IsProd]
Resources:
  B:
    Type: AWS::S3::Bucket
    Properties:
      BucketName: !Sub
        - 'site-${Suffix}'
        - Suffix: !Join
            - '-'
            - - !If [Enabled, !Select [0, !Split [',', !Ref Colors]], !Select [1, !Split [',', !Ref Colors]]]
              - !If [IsProd, live, !If [Enabled, other, test]]
  C: {Type: 'AWS::S3::Bucket', Condition: Enabled}
""")
    cfg = tmp_path / "config.yml"
    params = f", parameters: {{Stage: {mode}}}" if mode else ""
    cfg.write_text("roots: [{id: site, kind: cfn, path: main.yml" + params + "}]")
    graph = analyze_project(tmp_path, cfg)
    if expected:
        suffix = "live" if mode == "prod" else "test"
        assert logical(graph, "B")["physical_name"] == f"site-{expected}-{suffix}"
        assert logical(graph, "C")["state"] == ("true" if mode == "prod" else "false")
    else:
        assert logical(graph, "C")["state"] == "unknown"
        assert "physical_name" not in logical(graph, "B")
        assert "UNRESOLVED_CONDITION" in {d["code"] for d in graph["diagnostics"]}


@pytest.mark.parametrize("other", ["same", "duplicate", "different", "unknown"])
def test_import_from_grandchild_preserves_scope_and_trace(tmp_path, other):
    (tmp_path / "root.yaml").write_text("""Resources:
  Child:
    Type: AWS::CloudFormation::Stack
    Properties:
      TemplateURL: child.yaml
      Parameters: {Site: shop}
""")
    (tmp_path / "child.yaml").write_text("""Parameters:
  Site: {Type: String}
Resources:
  Inner:
    Type: AWS::CloudFormation::Stack
    Properties:
      TemplateURL: !Sub 'https://example.s3.amazonaws.com/${Site}/store.yaml'
      Parameters: {Site: !Ref Site}
Outputs:
  Store: {Value: !GetAtt Inner.Outputs.Store}
""")
    (tmp_path / "store.yaml").write_text("""Parameters:
  Site: {Type: String}
Resources:
  Bucket: {Type: 'AWS::S3::Bucket'}
Outputs:
  Store:
    Value: !Ref Bucket
    Export: {Name: !Sub '${Site}-bucket'}
""")
    (tmp_path / "reader.yaml").write_text("""Resources:
  Reader:
    Type: AWS::Lambda::Function
    Properties:
      Environment:
        Variables:
          DATA:
            Fn::ImportValue: !Join ['-', [shop, bucket]]
""")
    initial = analyze_project(tmp_path, None)
    overrides = {
        key: {"region": "us-east-1", "account_id": "111111111111"} for key in initial["cfn"]
    }
    reader = next(k for k, v in initial["cfn"].items() if v["file"] == "reader.yaml")
    if other == "duplicate":
        (tmp_path / "root.yaml").write_text(
            (tmp_path / "root.yaml")
            .read_text()
            .replace(
                "  Child:",
                "  Second:\n    Type: AWS::CloudFormation::Stack\n"
                "    Properties: {TemplateURL: child.yaml, Parameters: {Site: shop}}\n  Child:",
            )
        )
    elif other == "different":
        overrides[reader]["region"] = "us-west-2"
    elif other == "unknown":
        overrides.pop(reader)
    graph = analyze_project(tmp_path, None, cfn_inputs=overrides)
    imports = [
        r
        for r in graph["references"].values()
        if r["kind"] == "IMPORT_VALUE" and r["source_entity"].endswith("#Reader")
    ]
    assert len(imports) == 1
    ref = imports[0]
    if other == "same":
        assert ref["status"] == "resolved"
        assert ref["resolved_target_ids"] == [logical(graph, "Bucket")["id"]]
        assert len(graph["nodes"]) == 4
    else:
        assert not ref["resolved_target_ids"]
        issue = {
            "duplicate": "IMPORT_AMBIGUOUS",
            "different": "IMPORT_NOT_FOUND",
            "unknown": "IMPORT_SCOPE_UNKNOWN",
        }[other]
        assert issue in {d["code"] for d in graph["diagnostics"]}


def test_dynamic_parameter_names_and_active_branches_only(tmp_path):
    (tmp_path / "app.yml").write_text("""Parameters:
  Stage: {Type: String, Default: live}
Conditions:
  Live: !Equals [!Ref Stage, live]
Resources:
  Flag: {Type: 'AWS::SSM::Parameter', Properties: {Type: String, Name: /live/flag, Value: redacted}}
  Old: {Type: 'AWS::SSM::Parameter', Properties: {Type: String, Name: /old/flag, Value: disabled}}
  Secret: {Type: 'AWS::SecretsManager::Secret', Properties: {Name: live-db}}
  Reader:
    Type: AWS::Lambda::Function
    Properties:
      Environment:
        Variables:
          Flag: !If [Live, !Sub '{{resolve:ssm-secure:/${Stage}/flag:2}}', '{{resolve:ssm:/old/flag}}']
          Key: !Join ['', ['{{resolve:secretsmanager:', !Ref Stage, '-db:SecretString:PRIVATE_FIELD}}']]
          Unmapped: !Sub '{{resolve:ssm:/${Unknown}/flag}}'
""")
    graph = analyze_project(tmp_path, None)
    assert "PRIVATE_FIELD" not in json.dumps(graph)
    refs = [edge for edge in graph["edges"] if edge["kind"] == "CONFIG_REFERENCE"]
    assert sorted(e["target_id"].split("#")[-1] for e in refs) == ["Flag", "Secret"]
    assert all(e["status"] == "conditional" for e in refs)
    assert "CFN_DYNAMIC_UNRESOLVED" in {d["code"] for d in graph["diagnostics"]}


def test_userdata_read_only_hints_follow_the_selected_script(tmp_path):
    (tmp_path / "boot.yaml").write_text("""Parameters:
  Stage: {Type: String, Default: prod}
Conditions:
  Prod: !Equals [!Ref Stage, prod]
Resources:
  Cfg: {Type: 'AWS::SSM::Parameter', Properties: {Name: /prod/config, Type: String, Value: sample}}
  Key: {Type: 'AWS::SecretsManager::Secret', Properties: {Name: prod-key}}
  Host:
    Type: AWS::EC2::LaunchTemplate
    Properties:
      LaunchTemplateData:
        UserData:
          Fn::Base64:
            Fn::If:
              - Prod
              - !Sub |
                  # aws s3 ls s3://not-executed
                  aws ssm get-parameter --name "/${Stage}/config"
                  aws secretsmanager get-secret-value --secret-id=${Stage}-key
                  echo PRIVATE_BODY
              - 'mysql --host=disabled'
""")
    graph = analyze_project(tmp_path, None)
    assert "PRIVATE_BODY" not in json.dumps(graph)
    assert logical(graph, "Host")["bootstrap"]["operations"] == ["SSM", "SecretsManager"]
    edges = [e for e in graph["edges"] if e["kind"] == "BOOTSTRAP"]
    assert sorted(e["target_id"].split("#")[-1] for e in edges) == ["Cfg", "Key"]
    assert all(e["status"] == "conditional" for e in edges)


def test_dynamic_reference_keeps_unavailable_and_duplicate_names_unlinked(tmp_path):
    (tmp_path / "main.yml").write_text("""Parameters:
  Hidden: {Type: String, NoEcho: true, Default: PRIVATE_TOKEN}
Resources:
  First: {Type: 'AWS::SSM::Parameter', Properties: {Name: /a, Type: String, Value: sample}}
  Second: {Type: 'AWS::SSM::Parameter', Properties: {Name: /a, Type: String, Value: sample}}
  Host:
    Type: AWS::EC2::Instance
    Properties:
      UserData: !Sub |
        aws ssm get-parameter --name ${First}
        # aws secretsmanager get-secret-value --secret-id demo
      Tags:
        - {Key: A, Value: !Sub '{{resolve:ssm:${First}}}'}
        - {Key: B, Value: !Sub '{{resolve:secretsmanager:${Hidden}:SecretString}}'}
""")
    graph = analyze_project(tmp_path, None)
    assert "PRIVATE_TOKEN" not in json.dumps(graph)
    assert not any(e["kind"] in {"CONFIG_REFERENCE", "BOOTSTRAP"} for e in graph["edges"])
    codes = {d["code"] for d in graph["diagnostics"]}
    assert {"CFN_DYNAMIC_AMBIGUOUS", "CFN_DYNAMIC_UNRESOLVED", "CFN_STARTUP_AMBIGUOUS"} <= codes


def test_join_keeps_empty_split_fields_and_omits_no_value(tmp_path):
    (tmp_path / "site.yaml").write_text("""Conditions:
  Enabled: !Equals [yes, no]
Resources:
  Queue:
    Type: AWS::SQS::Queue
    Properties:
      QueueName: !Join
        - '-'
        - - demo
          - !Select [1, !Split [',', 'one,,three']]
          - !If [Enabled, hidden, !Ref 'AWS::NoValue']
          - !Select [2, !Split [',', 'one,,three']]
""")
    graph = analyze_project(tmp_path, None)
    assert logical(graph, "Queue")["physical_name"] == "demo--three"


@pytest.mark.parametrize("override", [{}, {"region": "us-west-2"}, {"account_id": "222222222222"}])
def test_dynamic_and_bootstrap_names_respect_nested_scope(tmp_path, override):
    (tmp_path / "root.yaml").write_text("""Resources:
  Flag: {Type: 'AWS::SSM::Parameter', Properties: {Name: /prod/flag, Type: String, Value: test}}
  Key: {Type: 'AWS::SecretsManager::Secret', Properties: {Name: prod-key}}
  Child: {Type: 'AWS::CloudFormation::Stack', Properties: {TemplateURL: child.yaml}}
""")
    (tmp_path / "child.yaml").write_text("""Resources:
  Host:
    Type: AWS::EC2::Instance
    Properties:
      UserData: |
        aws ssm get-parameter --name /prod/flag
        aws secretsmanager get-secret-value --secret-id prod-key
      Tags:
        - {Key: A, Value: '{{resolve:ssm:/prod/flag}}'}
        - {Key: B, Value: '{{resolve:secretsmanager:prod-key:SecretString}}'}
""")
    (root,) = analyze_project(tmp_path, None)["cfn"]
    inputs = {
        root: {"region": "us-east-1", "account_id": "111111111111"},
        root + "/Child": override,
    }
    graph = analyze_project(tmp_path, None, cfn_inputs=inputs)
    edges = [e for e in graph["edges"] if e["kind"] in {"CONFIG_REFERENCE", "BOOTSTRAP"}]
    if override:
        assert not edges
        codes = {d["code"] for d in graph["diagnostics"]}
        assert {"CFN_DYNAMIC_UNRESOLVED", "CFN_STARTUP_UNRESOLVED"} <= codes
    else:
        assert sorted(e["kind"] for e in edges) == ["BOOTSTRAP"] * 2 + ["CONFIG_REFERENCE"] * 2


def test_ssm_startup_respects_an_explicit_cli_target(tmp_path):
    (tmp_path / "main.yml").write_text("""Resources:
  Flag: {Type: 'AWS::SSM::Parameter', Properties: {Name: /prod/flag, Type: String, Value: test}}
  Host:
    Type: AWS::EC2::Instance
    Properties:
      UserData: |
        aws ssm get-parameter --name /prod/flag --region us-west-2
        aws ssm get-parameter --name /prod/flag --profile elsewhere
""")
    (root,) = analyze_project(tmp_path, None)["cfn"]
    for region in ("us-east-1", "us-west-2"):
        g = analyze_project(tmp_path, None, cfn_inputs={root: {"region": region}})
        assert any(e["kind"] == "BOOTSTRAP" for e in g["edges"]) == (region == "us-west-2")
