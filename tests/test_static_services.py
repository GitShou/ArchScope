import json

from archscope.adapters import parse
from archscope.services_static import STATIC_TYPES


def cases(tmp_path, cf, tf):
    (tmp_path / "c.yaml").write_text("Resources:\n" + cf, encoding="utf8")
    (tmp_path / "main.tf").write_text(tf, encoding="utf8")
    for k, path in [("cfn", tmp_path / "c.yaml"), ("terraform", tmp_path)]:
        yield parse(tmp_path, [("base", k, path)])


def test_all_static_services(tmp_path):
    cf = "".join(f"  Item{i}: {{Type: '{t}'}}\n" for i, t in enumerate(STATIC_TYPES.values()))
    tf = "".join(f'resource "{k}" "item" {{}}\n' for k in STATIC_TYPES)
    for result in cases(tmp_path, cf, tf):
        assert set(STATIC_TYPES.values()) == {n["type"] for n in result["nodes"].values()}
        assert not any(d["code"] == "UNSUPPORTED_RESOURCE_TYPE" for d in result["diagnostics"])


def test_service_targets(tmp_path):
    cf = """  Role: {Type: 'AWS::IAM::Role'}
  Fn: {Type: 'AWS::Lambda::Function'}
  Flow:
    Type: AWS::StepFunctions::StateMachine
    Properties:
      RoleArn: !GetAtt Role.Arn
      Definition:
        StartAt: A
        States:
          A: {Type: Task, Resource: !GetAtt Fn.Arn, End: true}
  Sch:
    Type: AWS::Scheduler::Schedule
    Properties:
      GroupName: !Ref SGroup
      Target: {Arn: !Ref Flow, RoleArn: !GetAtt Role.Arn, DeadLetterConfig: {Arn: !GetAtt Failed.Arn}}
  SGroup: {Type: 'AWS::Scheduler::ScheduleGroup'}
  Failed: {Type: 'AWS::SQS::Queue'}
  ACL: {Type: 'AWS::WAFv2::WebACL', Properties: {Scope: REGIONAL}}
  Protect:
    Type: AWS::WAFv2::WebACLAssociation
    Properties: {ResourceArn: !Ref LB, WebACLArn: !GetAtt ACL.Arn}
  LB: {Type: 'AWS::ElasticLoadBalancingV2::LoadBalancer'}
  Subnet: {Type: 'AWS::EC2::Subnet'}
  Domain:
    Type: AWS::OpenSearchService::Domain
    Properties: {VPCOptions: {SubnetIds: [!Ref Subnet]}}
  Document: {Type: 'AWS::SSM::Document'}
  Binding:
    Type: AWS::SSM::Association
    Properties: {Name: !Ref Document}
  Param: {Type: 'AWS::SSM::Parameter', Properties: {Type: String, Value: DO_NOT_LEAK}}
"""
    tf = """resource "aws_iam_role" "role" {}
resource "aws_lambda_function" "job" {}
resource "aws_sfn_state_machine" "state" {
  role_arn=aws_iam_role.role.arn
  definition=jsonencode({States = { Q = {Type="Task",Resource=aws_lambda_function.job.arn}}})
}
resource "aws_scheduler_schedule" "run" {
  group_name=aws_scheduler_schedule_group.g.name
  target {
    arn=aws_sfn_state_machine.state.arn
    role_arn=aws_iam_role.role.arn
    dead_letter_config { arn=aws_sqs_queue.jobs.arn }
  }
}
resource "aws_scheduler_schedule_group" "g" {}
resource "aws_sqs_queue" "jobs" {}
resource "aws_wafv2_web_acl" "acl" { scope="REGIONAL" }
resource "aws_lb" "front" {}
resource "aws_wafv2_web_acl_association" "link" {
 resource_arn=aws_lb.front.arn
 web_acl_arn=aws_wafv2_web_acl.acl.arn
}
resource "aws_subnet" "private" {}
resource "aws_opensearch_domain" "d" {
 vpc_options { subnet_ids=[aws_subnet.private.id] }
}
resource "aws_ssm_document" "x" { name="test" }
resource "aws_ssm_association" "a" { name=aws_ssm_document.x.name }
resource "aws_ssm_parameter" "p" { value="DO_NOT_LEAK" }
"""
    for g in cases(tmp_path, cf, tf):
        nodes = g["nodes"]
        assert "DO_NOT_LEAK" not in json.dumps(g)
        facts = {(e["kind"], nodes[e["target_id"]]["type"].split("::")[-1]) for e in g["edges"]}
        expected = {
            ("ROLE", "Role"),
            ("INVOKE", "Function"),
            ("PROTECTS", "LoadBalancer"),
            ("EVENT", "StateMachine"),
            ("ASSOCIATION", "Document"),
            ("ASSOCIATION", "Subnet"),
            ("DEAD_LETTER", "Queue"),
            ("CONTAINS", "Schedule"),
        }
        assert not expected - facts, expected - facts


def test_unknown_workflow_disabled_and_wrong_scope(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        """Resources:
  Fn: {Type: 'AWS::Lambda::Function'}
  Flow:
    Type: AWS::StepFunctions::StateMachine
    Properties:
      Definition:
        States:
          A: {Type: Task, Resource: !GetAtt Fn.Arn, Credentials: {RoleArn: other}}
          B: {Type: Task, Resource: 'arn:aws:states:::lambda:invoke', Parameters: {'FunctionName.$': '$.dynamic'}}
  Sch:
    Type: AWS::Scheduler::Schedule
    Properties: {State: DISABLED, Target: {Arn: !Ref Flow}}
  ACL: {Type: 'AWS::WAFv2::WebACL', Properties: {Scope: CLOUDFRONT}}
  Protect:
    Type: AWS::WAFv2::WebACLAssociation
    Properties: {ResourceArn: !Ref LB, WebACLArn: !GetAtt ACL.Arn}
  LB: {Type: 'AWS::ElasticLoadBalancingV2::LoadBalancer'}
""",
        encoding="utf8",
    )
    g = parse(tmp_path, [("base", "cfn", p)])
    assert not any(
        e["kind"] in {"EVENT", "INVOKE", "PROTECTS"} and e["status"] != "inactive"
        for e in g["edges"]
    )
    assert any(d["code"] == "WORKFLOW_TARGET_UNRESOLVED" for d in g["diagnostics"])


def test_role_paths_distinct_states_and_waf_target(tmp_path):
    cf = """  Role: {Type: 'AWS::IAM::Role'}
  Fn: {Type: 'AWS::Lambda::Function'}
  Other: {Type: 'AWS::Lambda::Function'}
  Flow:
    Type: AWS::StepFunctions::StateMachine
    Properties:
      Definition:
        States:
          Step_A: {Type: Task, Resource: !GetAtt Fn.Arn}
          StepA: {Type: Task, Resource: !GetAtt Other.Arn}
          C: {Type: Task, Resource: !GetAtt Fn.Arn, Credentials: {RoleArn: !GetAtt Role.Arn}}
  ACL: {Type: 'AWS::WAFv2::WebACL', Properties: {Scope: REGIONAL}}
  Protect:
    Type: AWS::WAFv2::WebACLAssociation
    Properties: {ResourceArn: !GetAtt Role.Arn, WebACLArn: !GetAtt ACL.Arn}
"""
    tf = """resource "aws_lambda_function" "job" {}
resource "aws_scheduler_schedule" "run" {
  count = 0
  target { arn=aws_lambda_function.job.arn }
}
resource "aws_wafv2_web_acl" "acl" { scope="REGIONAL" }
resource "aws_lb" "front" { load_balancer_type="network" }
resource "aws_wafv2_web_acl_association" "link" {
 resource_arn=aws_lb.front.arn
 web_acl_arn=aws_wafv2_web_acl.acl.arn
}
"""
    c, t = cases(tmp_path, cf, tf)
    assert len({e["target_id"] for e in c["edges"] if e["kind"] == "INVOKE"}) == 2
    for g in (c, t):
        assert not any(
            e["kind"] in {"ROLE", "PROTECTS", "EVENT"} and e["status"] != "inactive"
            for e in g["edges"]
        )


def test_sensitive_defaults_stay_opaque_in_new_expressions(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        """Parameters:
  Token: {Type: String, Default: 'PRIVATE_TOKEN,suffix'}
Resources:
  Bucket:
    Type: AWS::S3::Bucket
    Properties:
      BucketName: !Select [0, !Split [',', !Ref Token]]
""",
        encoding="utf8",
    )
    assert "PRIVATE_TOKEN" not in json.dumps(parse(tmp_path, [("base", "cfn", p)]))


def test_mismatched_task_and_indirect_target_are_not_destinations(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        """Resources:
  Table: {Type: 'AWS::DynamoDB::Table'}
  Flow:
    Type: AWS::StepFunctions::StateMachine
    Properties:
      Definition:
        States:
          A: {Type: Task, Resource: 'arn:aws:states:::lambda:invoke', Parameters: {FunctionName: !Ref Table}}
          B: {Type: Task, Resource: 'arn:aws:states:::dynamodb:putItem', Parameters: {TableName: !Ref Table}}
  Param: {Type: 'AWS::SSM::Parameter'}
  Binding:
    Type: AWS::SSM::Association
    Properties:
      Targets: [{Key: 'tag:Group', Values: [!GetAtt Param.Value]}]
  Jobs:
    Type: AWS::Scheduler::Schedule
    Properties:
      ScheduleExpression: rate(5 minutes)
      Target: {Arn: !Ref Flow, Input: PRIVATE_PAYLOAD}
""",
        encoding="utf8",
    )
    g = parse(tmp_path, [("base", "cfn", p)])
    assert sum(e["kind"] == "DATA_ACCESS" for e in g["edges"]) == 1
    assert any(d["code"] == "WORKFLOW_TARGET_UNRESOLVED" for d in g["diagnostics"])
    assert not any(e["kind"] == "ASSOCIATION" for e in g["edges"])
    assert any(e["kind"] == "CONFIG_REFERENCE" for e in g["edges"])
    assert "rate(5 minutes)" in json.dumps(g) and "PRIVATE_PAYLOAD" not in json.dumps(g)
