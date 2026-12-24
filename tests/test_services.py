from unittest.mock import Mock

import pytest
from botocore import xform_name
from botocore.session import Session
from botocore.validate import validate_parameters

from archscope.aws import collect, compare
from archscope.catalog import SOURCES, pagination
from archscope.cli import analyze_project
from archscope.mapping import plan_hints

ACCOUNT = "111111111111"


def test_every_collector_matches_sdk():
    sdk = Session()
    session = Mock()

    def client(service, **kw):
        api = Mock()
        model = sdk.get_service_model(service)

        def register(method, field, key, attrs):
            op = model.operation_model(
                next(o for o in model.operation_names if xform_name(o) == method)
            )
            output = op.output_shape
            for name in field.split("."):
                output = output.members[name]
            row = output.member
            if field == "Reservations":
                row = row.members["Instances"].member
            if key != ".":
                assert {key, *attrs} <= row.members.keys()
            incoming, outgoing = pagination(service, method)
            if incoming:
                assert incoming in op.input_shape.members
            else:
                assert method in {"list_domain_names", "list_resources_for_web_acl"}

            def page(**params):
                validate_parameters(params, op.input_shape)
                value = "sample" if key == "." else {key: "sample"}
                if method == "list_schedules":
                    value.update(
                        GroupName="default",
                        Arn="arn:aws:scheduler:ap-northeast-1:111111111111:schedule/default/sample",
                    )
                if service == "wafv2" and key != ".":
                    value.update(
                        Name="sample",
                        ARN="arn:aws:wafv2:ap-northeast-1:111111111111:regional/webacl/sample/sample",
                    )
                if field == "Reservations":
                    value = {"Instances": [value]}
                payload = {field.split(".")[-1]: [] if incoming in params else [value]}
                if incoming and incoming not in params:
                    payload[outgoing] = "next"
                return {"DistributionList": payload} if service == "cloudfront" else payload

            setattr(api, method, page)

        for svc, m, f, k, a in SOURCES.values():
            if svc == service:
                register(m, f, k, a)

        def detail(name, response):
            model_op = model.operation_model(name)

            def run(**params):
                validate_parameters(params, model_op.input_shape)
                assert set(response) <= model_op.output_shape.members.keys()
                return response

            setattr(api, xform_name(name), run)

        if service == "stepfunctions":
            detail("DescribeStateMachine", {"stateMachineArn": "sample"})
        if service == "opensearch":
            detail("DescribeDomains", {"DomainStatusList": [{"DomainName": "sample"}]})
        if service == "opensearchserverless":
            detail("BatchGetCollection", {"collectionDetails": [{"id": "sample"}]})
        if service == "wafv2":
            for typ in ("WebACL", "RuleGroup", "IPSet"):
                detail(
                    "Get" + typ,
                    {
                        typ: {
                            "Name": "sample",
                            "Id": "sample",
                            "ARN": "arn:aws:wafv2:ap-northeast-1:111111111111:regional/webacl/sample/sample",
                        }
                    },
                )
        if service == "scheduler":
            detail(
                "GetSchedule",
                {"Arn": "arn:aws:scheduler:ap-northeast-1:111111111111:schedule/default/sample"},
            )
        if service == "rds":
            detail("DescribeDBProxyTargets", {"Targets": []})
        if service == "elbv2":
            detail("DescribeListeners", {"Listeners": []})
        if service == "cognito-idp":
            detail("ListIdentityProviders", {"Providers": []})
        if service == "iam":
            detail("ListAttachedRolePolicies", {"AttachedPolicies": []})
        if service == "route53":
            detail("ListResourceRecordSets", {"ResourceRecordSets": [], "IsTruncated": False})
        if service == "lambda":
            detail("ListEventSourceMappings", {"EventSourceMappings": []})
        if service == "eks":
            detail("DescribeCluster", {"cluster": {"name": "sample"}})
        if service == "sts":
            api.get_caller_identity.return_value = {"Account": ACCOUNT}
        if service == "ecs":
            api.describe_services.return_value = {
                "services": [{"serviceArn": "sample", "launchType": "FARGATE"}]
            }
        if service == "cloudwatch":

            def alarms(**kw):
                validate_parameters(kw, model.operation_model("DescribeAlarms").input_shape)
                return {kw["AlarmTypes"][0] + "s": [{"AlarmName": "test"}]}

            api.describe_alarms = alarms
        return api

    session.client.side_effect = client
    snap = collect(ACCOUNT, "ap-northeast-1", session=session)
    assert {k: v for k, v in snap["coverage"].items() if v != "complete"} == {}
    assert {row["type"] for row in snap["items"]} == set(SOURCES)
    assert "FARGATE" in str(snap)
    assert len(SOURCES) == 65
    assert not snap["failures"]
    nodes = {r["type"]: {"type": r["type"]} for r in snap["items"]}
    assert all(
        r["status"] == "present"
        for r in compare(nodes, snap, {r["type"]: r["id"] for r in snap["items"]})
    )


def test_docdb_and_valkey():
    s = Mock()
    a = s.client.return_value
    a.get_caller_identity.return_value = {"Account": ACCOUNT}
    a.describe_db_clusters.return_value = {
        "DBClusters": [
            {"DBClusterIdentifier": engine, "Engine": engine, "MasterUsername": "secret"}
            for engine in ("docdb", "aurora", "neptune")
        ]
    }
    a.describe_replication_groups.return_value = {
        "ReplicationGroups": [
            {"ReplicationGroupId": "valkey", "Engine": "valkey", "AuthToken": "secret"}
        ]
    }
    a.list_stack_resources.return_value = {
        "StackResourceSummaries": [
            {
                "LogicalResourceId": "Data",
                "PhysicalResourceId": "docdb",
                "ResourceType": "AWS::DocDB::DBCluster",
            }
        ]
    }
    snap = collect(ACCOUNT, "ap-northeast-1", session=s, stacks=["dev"])
    assert "secret" not in str(snap)
    assert {r["id"] for r in snap["items"]} == {"docdb", "aurora", "valkey"}
    node = {
        "type": "AWS::DocDB::DBCluster",
        "logical_id": "Data",
        "stack_id": "app",
        "expected": {"Engine": "other"},
    }
    row = compare({"n": node}, snap, {}, {"app": "dev"})[0]
    assert (row["via"], row["status"]) == ("stack", "changed")


def test_plan_and_arn():
    resource = {
        "mode": "managed",
        "type": "aws_instance",
        "address": "aws_instance.web",
        "values": {"arn": "arn:aws:test", "id": "secret"},
        "sensitive_values": {"id": True},
    }
    hints = plan_hints({"planned_values": {"root_module": {"resources": [resource]}}})
    assert "secret" not in str(hints)
    kind = "AWS::EC2::Instance"
    item = {
        "type": kind,
        "id": "i-1",
        "arn": "arn:aws:test",
        "properties": {},
        "tags": {"Name": "aws_instance.web"},
    }
    snap = {"items": [item], "coverage": {kind: "complete"}}
    n = {"type": kind, "logical_id": "aws_instance.web", "input_type": "aws_instance"}
    assert compare({"n": n}, snap, {}, plan=hints)[0]["id"] == "i-1"
    assert not snap["unmanaged_candidates"]
    assert compare({"n": n}, snap, {"n": "arn:aws:test"})[0]["via"] == "manual"
    ambiguous = compare({"n": n, "m": n}, snap, {}, plan=hints)
    assert all(r["status"] == "unknown" and r["candidates"] == ["i-1"] for r in ambiguous)
    assert len(snap["unmanaged_candidates"]) == 1


@pytest.mark.parametrize(
    "tf,kind",
    [
        ("docdb_cluster", "DocDB::DBCluster"),
        ("elasticache_replication_group", "ElastiCache::ReplicationGroup"),
        ("rds_cluster", "RDS::DBCluster"),
        ("cognito_user_pool", "Cognito::UserPool"),
        ("cloudwatch_metric_alarm", "CloudWatch::Alarm"),
    ],
)
def test_tf(tmp_path, tf, kind):
    (tmp_path / "main.tf").write_text('resource "aws_' + tf + '" "main" { engine = "valkey" }')
    node = next(iter(analyze_project(tmp_path, None)["nodes"].values()))
    assert node["type"] == "AWS::" + kind
    if "elasticache" in tf:
        assert node["expected"]["Engine"] == "valkey"


def test_scoped_plan_and_multi_instance_comparison():
    kind = "AWS::EC2::Instance"
    node = {
        "type": kind,
        "logical_id": "aws_instance.web",
        "input_type": "aws_instance",
        "expected": {"InstanceType": "small"},
    }
    nodes = {
        "a": dict(node, stack_id="root/web", state="unknown"),
        "b": dict(node, stack_id="root/db"),
        "c": dict(node, stack_id="root"),
    }
    snap = {
        "items": [
            {
                "type": kind,
                "id": str(i),
                "properties": {"InstanceType": "large" if i == 2 else "small"},
            }
            for i in range(1, 5)
        ],
        "coverage": {kind: "complete"},
    }
    plan = {
        'module.web["east.1"].aws_instance.web[0]': "1",
        'module.web["west"].aws_instance.web["a.b"]': "2",
        "module.db.aws_instance.web": "3",
        "aws_instance.web": "4",
    }
    result = compare(nodes, snap, {}, plan=plan)
    assert [r["id"] for r in result] == [None, "3", "4"]
    assert result[0]["status"] == "unknown"
    assert [(x["id"], x["status"]) for x in result[0]["instances"]] == [
        ("1", "present"),
        ("2", "changed"),
    ]
    assert not snap["unmanaged_candidates"]
    assert compare(nodes, snap, {"a": "1"}, plan=plan)[0]["via"] == "manual"
    assert compare({**nodes, "other": nodes["a"]}, snap, {}, plan=plan)[0]["status"] == "unknown"
    assert (
        "instances" not in compare({"a": dict(nodes["a"], state="false")}, snap, {}, plan=plan)[0]
    )
    assert all(
        x["status"] == "unknown"
        for x in compare(
            {"a": node}, snap, {}, plan={"aws_instance.web[0]": "1", "aws_instance.web[1]": "1"}
        )[0]["instances"]
    )
