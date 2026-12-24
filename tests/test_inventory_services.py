"""AWS inventory contracts run entirely against mock clients and synthetic IDs."""

import json
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from archscope.adapters import parse
from archscope.aws import collect, compare, read_snapshot
from archscope.catalog import SOURCES
from archscope.inventory_details import WAF_RESOURCES
from archscope.services_static import KINDS

ACCOUNT = "111111111111"
REGION = "us-east-1"
SECRET = "payload-never-export"
WEB = "AWS::WAFv2::WebACL"
BINDING = "AWS::WAFv2::WebACLAssociation"
SCHEDULE = "AWS::Scheduler::Schedule"
PARAM = "AWS::SSM::Parameter"
DOMAIN = "AWS::OpenSearchService::Domain"
COLLECTION = "AWS::OpenSearchServerless::Collection"
FLOW = "AWS::StepFunctions::StateMachine"


def session_for(monkeypatch, *types):
    monkeypatch.setattr("archscope.aws.SOURCES", {t: SOURCES[t] for t in types})
    session = Mock()
    sdk = session.client.return_value
    sdk.get_caller_identity.return_value = {"Account": ACCOUNT}
    return session, sdk


@pytest.mark.parametrize("kind", sorted(KINDS))
@pytest.mark.parametrize("scenario", ["permission_denied", "throttled", "api_limit"])
def test_new_types_fail_closed(monkeypatch, kind, scenario):
    types = (WEB, BINDING) if kind == BINDING else (kind,)
    session, sdk = session_for(monkeypatch, *types)
    if kind == BINDING:
        sdk.list_web_acls.return_value = {
            "WebACLs": [{"Name": "entry", "Id": "a", "ARN": "arn:aws:example"}]
        }
    code = "AccessDeniedException" if scenario == "permission_denied" else "ThrottlingException"
    getattr(sdk, SOURCES[kind][1]).side_effect = ClientError(
        {"Error": {"Code": code, "Message": SECRET}}, "List"
    )
    budget = 1 if scenario == "api_limit" else 100
    result = collect(ACCOUNT, "ap-northeast-1", limit=budget, session=session)
    assert result["calls"] <= budget and result["coverage"][kind] != "complete"
    assert SECRET not in json.dumps(result)
    if budget > 1 or kind != BINDING:
        assert any(f["type"] == kind and f["reason"] == scenario for f in result["failures"])
    assert compare({"n": {"type": kind}}, result, {"n": "not-listed"})[0]["status"] == "unknown"


def test_ssm_projects_metadata_only_and_compares_declared_type(monkeypatch, tmp_path):
    kinds = (PARAM, "AWS::SSM::Document", "AWS::SSM::Association")
    session, sdk = session_for(monkeypatch, *kinds)
    sdk.describe_parameters.return_value = {
        "Parameters": [
            {"Name": "/site/flag", "Type": "SecureString", "Value": SECRET, "KeyId": SECRET}
        ]
    }
    sdk.list_documents.return_value = {
        "DocumentIdentifiers": [{"Name": "doc", "DocumentType": "Command", "Content": SECRET}]
    }
    sdk.list_associations.return_value = {
        "Associations": [
            {
                "Name": "doc",
                "AssociationName": "sync",
                "AssociationId": "id",
                "Parameters": {"Token": [SECRET]},
                "Targets": [
                    {"Key": "tag:Name", "Values": [SECRET]},
                    {"Key": "InstanceIds", "Values": ["i-1"]},
                ],
            }
        ]
    }
    result = collect(ACCOUNT, REGION, session=session)
    file = tmp_path / "base.yml"
    file.write_text(f"""Resources:
  P: {{Type: 'AWS::SSM::Parameter', Properties: {{Name: /site/flag, Value: {SECRET}, Type: String}}}}
  D: {{Type: 'AWS::SSM::Document', Properties: {{Name: doc, DocumentType: Command}}}}
  A: {{Type: 'AWS::SSM::Association', Properties: {{Name: doc, AssociationName: sync}}}}
""")
    nodes = parse(tmp_path, [("test", "cfn", file)])["nodes"]
    rows = compare(nodes, result, {})
    assert {nodes[r["node"]]["type"]: r["status"] for r in rows} == dict(
        zip(kinds, ["changed", "present", "present"])
    )
    assert {r["target_id"] for r in result["relations"]} == {"doc", "i-1"}
    sdk.list_documents.assert_called_once_with(Filters=[{"Key": "Owner", "Values": ["Self"]}])
    sdk.get_parameter.assert_not_called()
    sdk.get_document.assert_not_called()
    assert SECRET not in json.dumps([nodes, result, rows])
    file.write_text(json.dumps(result))
    snapshot = read_snapshot(file)
    assert snapshot["source"] == "snapshot" and "account" not in snapshot


def test_regional_associations_are_not_cloudfront(monkeypatch):
    session, sdk = session_for(monkeypatch, WEB, BINDING)

    def acl(scope):
        return {
            "Name": "public",
            "Id": scope,
            "ARN": "arn:aws:wafv2:us-east-1:" + ACCOUNT + ":" + scope,
            "Description": SECRET,
        }

    sdk.list_web_acls.side_effect = lambda Scope: {"WebACLs": [acl(Scope)]}
    sdk.get_web_acl.side_effect = lambda Scope, **kw: {
        "WebACL": {
            **acl(Scope),
            "Rules": [
                {
                    "Statement": {
                        "NotStatement": {
                            "Statement": {"IPSetReferenceStatement": {"ARN": "arn:aws:wafv2:ip"}}
                        }
                    }
                }
            ],
        }
    }
    resource = "arn:aws:elasticloadbalancing:us-east-1:" + ACCOUNT + ":loadbalancer/app/test/id"

    def targets(WebACLArn, ResourceType):
        assert WebACLArn.endswith(":REGIONAL")
        return {"ResourceArns": [resource] if ResourceType == "APPLICATION_LOAD_BALANCER" else []}

    sdk.list_resources_for_web_acl.side_effect = targets
    result = collect(ACCOUNT, REGION, session=session)
    nodes = {
        k: {"type": WEB, "physical_name": "public", "expected": {"Scope": k}}
        for k in ("REGIONAL", "CLOUDFRONT")
    }
    nodes["link"] = {"type": BINDING, "physical_name": resource}
    rows = compare(nodes, result, {})
    assert [r["id"] for r in rows] == ["REGIONAL", "CLOUDFRONT", resource]
    assert all(r["status"] == "present" for r in rows)
    assert SECRET not in json.dumps(result)
    assert sdk.list_resources_for_web_acl.call_count == len(WAF_RESOURCES)
    assert any(r["relation"] == "ip_set" for r in result["relations"])
    assert sum(r["relation"] == "protects" for r in result["relations"]) == 1
    assert (
        compare({"n": {"type": WEB, "physical_name": "public"}}, result, {})[0]["status"]
        == "unknown"
    )


def test_scheduler_identity_includes_group_and_ignores_input(monkeypatch, tmp_path):
    session, sdk = session_for(monkeypatch, SCHEDULE)

    def row(group):
        return {
            "GroupName": group,
            "Name": "run",
            "State": "DISABLED",
            "Arn": f"arn:aws:scheduler:{REGION}:{ACCOUNT}:schedule/{group}/run",
            "Target": {"Arn": "arn:aws:sqs:queue"},
        }

    sdk.list_schedules.return_value = {"Schedules": [row(g) for g in ("default", "night")]}
    sdk.get_schedule.side_effect = lambda Name, GroupName: {
        **row(GroupName),
        "Target": {
            "Input": SECRET,
            "RoleArn": "arn:aws:iam:role",
            "DeadLetterConfig": {"Arn": "arn:aws:sqs:dlq"},
        },
    }
    result = collect(ACCOUNT, REGION, session=session)
    p = tmp_path / "main.tf"
    p.write_text(
        'resource "aws_scheduler_schedule" "task" {\n name="run"\n group_name="night"\n state="ENABLED"\n}\n'
    )
    graph = parse(tmp_path, [("test", "terraform", tmp_path)])
    (r,) = compare(graph["nodes"], result, {})
    assert (r["id"], r["status"]) == ("night/run", "changed")
    assert {r["relation"] for r in result["relations"]} == {
        "disabled_target",
        "schedule_group",
        "dead_letter",
        "role",
    }
    assert SECRET not in json.dumps(result)


def test_opensearch_batch_and_state_machine_metadata(monkeypatch):
    session, sdk = session_for(monkeypatch, DOMAIN, COLLECTION, FLOW)
    sdk.list_domain_names.return_value = {
        "DomainNames": [{"DomainName": "svc"}, {"DomainName": "other"}]
    }
    sdk.describe_domains.return_value = {
        "DomainStatusList": [
            {"DomainName": "other", "EngineVersion": "wrong"},
            {
                "DomainName": "svc",
                "EngineVersion": "OpenSearch_2.17",
                "VPCOptions": {"SubnetIds": ["site"], "SecurityGroupIds": ["sg-1"]},
                "AccessPolicies": SECRET,
            },
        ]
    }
    sdk.list_collections.return_value = {
        "collectionSummaries": [{"name": "svc", "id": "abc", "arn": "arn:aws:aoss:collection/abc"}]
    }
    sdk.batch_get_collection.return_value = {
        "collectionDetails": [
            {
                "name": "svc",
                "id": "abc",
                "arn": "arn:aws:aoss:collection/abc",
                "type": "SEARCH",
                "description": SECRET,
            }
        ]
    }
    sdk.list_state_machines.return_value = {
        "stateMachines": [
            {"stateMachineArn": "arn:aws:states:svc", "name": "svc", "type": "STANDARD"}
        ]
    }
    sdk.describe_state_machine.return_value = {
        "stateMachineArn": "arn:aws:states:svc",
        "roleArn": "arn:aws:iam:role",
        "definition": SECRET,
    }
    result = collect(ACCOUNT, REGION, session=session)
    nodes = {k: {"type": k, "physical_name": "svc"} for k in (DOMAIN, COLLECTION, FLOW)}
    nodes[DOMAIN]["expected"] = {"EngineVersion": "OpenSearch_2.17"}
    nodes[COLLECTION]["expected"] = {"type": "VECTORSEARCH"}
    rows = compare(nodes, result, {})
    assert [(r["id"], r["status"]) for r in rows] == [
        ("svc", "present"),
        ("abc", "changed"),
        ("arn:aws:states:svc", "present"),
    ]
    assert {r["relation"] for r in result["relations"]} == {"subnet", "security_group", "role"}
    assert SECRET not in json.dumps(result)
    sdk.describe_state_machine.assert_called_once_with(
        stateMachineArn="arn:aws:states:svc", includedData="METADATA_ONLY"
    )


def test_service_relations_and_no_private_data(monkeypatch):
    types = (
        "AWS::EC2::Instance",
        "AWS::Lambda::Function",
        "AWS::RDS::DBCluster",
        "AWS::Route53::HostedZone",
        "AWS::CloudFront::Distribution",
        "AWS::IAM::Role",
        "AWS::CloudWatch::Alarm",
        "AWS::ElasticLoadBalancingV2::LoadBalancer",
    )
    session, sdk = session_for(monkeypatch, *types)
    sdk.describe_instances.return_value = {
        "Reservations": [
            {
                "Instances": [
                    {
                        "InstanceId": "i-1",
                        "NetworkInterfaces": [{"NetworkInterfaceId": "eni"}],
                        "IamInstanceProfile": {"Arn": "arn:aws:iam:profile"},
                        "BlockDeviceMappings": [{"Ebs": {"VolumeId": "vol"}}],
                    }
                ]
            }
        ]
    }
    sdk.list_functions.return_value = {
        "Functions": [
            {
                "FunctionName": "fn",
                "Role": "arn:aws:iam:role",
                "Layers": [{"Arn": "arn:aws:lambda:layer"}],
                "Environment": {"Variables": {"key": SECRET}},
            }
        ]
    }
    sdk.list_event_source_mappings.return_value = {
        "EventSourceMappings": [{"EventSourceArn": "arn:aws:sqs:queue"}]
    }
    sdk.describe_db_clusters.return_value = {
        "DBClusters": [
            {
                "DBClusterIdentifier": "cluster",
                "DBClusterMembers": [
                    {"DBInstanceIdentifier": "a", "IsClusterWriter": True},
                    {"DBInstanceIdentifier": "b", "IsClusterWriter": False},
                ],
            }
        ]
    }
    sdk.list_hosted_zones.return_value = {"HostedZones": [{"Id": "zone"}]}
    sdk.list_resource_record_sets.side_effect = [
        {
            "ResourceRecordSets": [{"Type": "TXT", "ResourceRecords": [{"Value": SECRET}]}],
            "IsTruncated": True,
            "NextRecordName": "a",
            "NextRecordType": "A",
        },
        {
            "ResourceRecordSets": [{"Type": "A", "AliasTarget": {"DNSName": "service.example."}}],
            "IsTruncated": False,
        },
    ]
    sdk.list_distributions.return_value = {
        "DistributionList": {
            "Items": [
                {
                    "Id": "dist",
                    "Origins": {
                        "Items": [
                            {
                                "Id": "origin",
                                "DomainName": "origin.example",
                                "CustomHeaders": SECRET,
                            }
                        ]
                    },
                    "DefaultCacheBehavior": {"TargetOriginId": "origin"},
                }
            ]
        }
    }
    sdk.list_roles.return_value = {
        "Roles": [{"RoleName": "role", "AssumeRolePolicyDocument": SECRET}]
    }
    sdk.list_attached_role_policies.return_value = {
        "AttachedPolicies": [{"PolicyArn": "arn:aws:iam:policy"}]
    }
    sdk.describe_alarms.return_value = {
        "MetricAlarms": [
            {
                "AlarmName": "alarm",
                "AlarmActions": ["arn:aws:sns:topic"],
                "Dimensions": [
                    {"Name": "FunctionName", "Value": "fn"},
                    {"Name": "internal", "Value": SECRET},
                ],
            }
        ]
    }
    sdk.describe_load_balancers.return_value = {
        "LoadBalancers": [{"LoadBalancerArn": "alb", "Type": "application"}]
    }
    sdk.describe_listeners.return_value = {"Listeners": [{"ListenerArn": "listener"}]}
    sdk.describe_rules.return_value = {
        "Rules": [
            {
                "RuleArn": "rule",
                "Conditions": SECRET,
                "Actions": [{"Type": "forward", "TargetGroupArn": "tg"}],
            }
        ]
    }
    result = collect(ACCOUNT, REGION, session=session)
    assert not result["failures"]
    assert {r["relation"] for r in result["relations"]} == {
        "network_interface",
        "instance_profile",
        "attached",
        "role",
        "layer",
        "event_source",
        "writer",
        "reader",
        "dns_alias",
        "origin",
        "behavior",
        "policy",
        "notification",
        "dimension",
        "listener",
        "rule",
        "forward",
    }
    assert SECRET not in json.dumps(result)


@pytest.mark.parametrize(("region", "account"), [("us-west-2", ACCOUNT), (REGION, "222222222222")])
def test_foreign_arn_cannot_match_same_name(monkeypatch, region, account):
    session, sdk = session_for(monkeypatch, PARAM)
    sdk.describe_parameters.return_value = {
        "Parameters": [{"Name": "test", "ARN": f"arn:aws:ssm:{region}:{account}:parameter/test"}]
    }
    snap = collect(ACCOUNT, REGION, session=session)
    assert snap["coverage"][PARAM] == "scope_mismatch" and not snap["items"]
    assert (
        compare({"n": {"type": PARAM, "physical_name": "test"}}, snap, {"n": "test"})[0]["status"]
        == "unknown"
    )


def test_ssm_ambiguous_alias_is_not_absence(monkeypatch):
    kind = "AWS::SSM::Association"
    session, sdk = session_for(monkeypatch, kind)
    sdk.list_associations.return_value = {
        "Associations": [{"AssociationName": "shared", "AssociationId": k} for k in ("a", "b")]
    }
    snap = collect(ACCOUNT, REGION, session=session)
    row = compare({"n": {"type": kind}}, snap, {"n": "shared"})[0]
    assert row["status"] == "unknown" and row["candidates"] == ["a", "b"]


def test_schedule_group_is_never_assumed_for_unresolved_reference(tmp_path):
    template = tmp_path / "site.yaml"
    template.write_text("""Resources:
  Group: {Type: 'AWS::Scheduler::ScheduleGroup'}
  Job: {Type: 'AWS::Scheduler::Schedule', Properties: {Name: run, GroupName: !Ref Group}}
  Daily: {Type: 'AWS::Scheduler::Schedule', Properties: {Name: daily}}
""")
    graph = parse(tmp_path, [("site", "cfn", template)])
    rows = {n["logical_id"]: n.get("physical_name") for n in graph["nodes"].values()}
    assert rows["Daily"] == "default/daily" and rows["Job"] is None


@pytest.mark.parametrize(("region", "account"), [("us-west-2", ACCOUNT), (REGION, "222222222222")])
def test_opensearch_detail_scope_is_checked_before_publishing(monkeypatch, region, account):
    session, sdk = session_for(monkeypatch, DOMAIN)
    sdk.list_domain_names.return_value = {
        "DomainNames": [{"DomainName": "foreign"}, {"DomainName": "local"}]
    }
    sdk.describe_domains.return_value = {
        "DomainStatusList": [
            {"DomainName": "local", "ARN": f"arn:aws:es:{REGION}:{ACCOUNT}:domain/local"},
            {
                "DomainName": "foreign",
                "ARN": f"arn:aws:es:{region}:{account}:domain/foreign",
                "VPCOptions": {"SubnetIds": ["foreign-subnet"]},
            },
        ]
    }
    snap = collect(ACCOUNT, REGION, session=session)
    assert snap["coverage"][DOMAIN] == "scope_mismatch"
    assert [item["id"] for item in snap["items"]] == ["local"]
    assert not snap["relations"]
    nodes = {x: {"type": DOMAIN, "physical_name": x} for x in ["foreign", "local"]}
    rows = compare(nodes, snap, {"foreign": "foreign"})
    assert [row["status"] for row in rows] == ["unknown", "present"]


@pytest.mark.parametrize("manual", [True, False])
def test_incomplete_association_name_is_a_candidate_only(monkeypatch, manual):
    kind = "AWS::SSM::Association"
    session, sdk = session_for(monkeypatch, kind)
    sdk.list_associations.side_effect = [
        {
            "Associations": [{"AssociationName": "shared", "AssociationId": "a"}],
            "NextToken": "more",
        },
        ClientError({"Error": {"Code": "AccessDenied"}}, "ListAssociations"),
    ]
    snap = collect(ACCOUNT, REGION, session=session)
    assert snap["coverage"][kind] != "complete"
    nodes = {"n": {"type": kind, "physical_name": "shared"}}
    row = compare(nodes, snap, {"n": "shared"} if manual else {})[0]
    assert row["status"] == "unknown" and row["id"] is None and row["candidates"] == ["a"]
    assert compare(nodes, snap, {"n": "a"})[0]["status"] == "present"


@pytest.mark.parametrize(
    ("kind", "identity", "properties", "alias"),
    [
        (FLOW, f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:flow", {"name": "flow"}, "flow"),
        (COLLECTION, "abc", {"name": "sample"}, "sample"),
        (WEB, "acl", {"Name": "site", "Scope": "REGIONAL"}, "REGIONAL/site"),
        ("AWS::SQS::Queue", f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/q", {}, "q"),
    ],
)
def test_other_incomplete_aliases_are_not_exact_ids(kind, identity, properties, alias):
    snap = {
        "items": [{"type": kind, "id": identity, "properties": properties}],
        "coverage": {kind: "partial"},
    }
    nodes = {"n": {"type": kind}}
    assert compare(nodes, snap, {"n": alias})[0]["status"] == "unknown"
    assert compare(nodes, snap, {"n": identity})[0]["status"] == "present"


def test_foreign_owner_and_detail_do_not_reach_relationships(monkeypatch):
    eks = "AWS::EKS::Cluster"
    vpc = "AWS::EC2::VPC"
    child = "AWS::EKS::Nodegroup"
    session, sdk = session_for(monkeypatch, vpc, eks, child)
    sdk.list_nodegroups.return_value = {"nodegroups": ["staff"]}
    sdk.describe_vpcs.return_value = {"Vpcs": [{"VpcId": "shared", "OwnerId": "222222222222"}]}
    sdk.list_clusters.return_value = {"clusters": ["remote"]}
    sdk.describe_cluster.return_value = {
        "cluster": {
            "name": "remote",
            "arn": f"arn:aws:eks:{REGION}:222222222222:cluster/remote",
            "resourcesVpcConfig": {"subnetIds": ["foreign-subnet"]},
        }
    }
    snap = collect(ACCOUNT, REGION, session=session)
    assert snap["coverage"] == {
        eks: "scope_mismatch",
        vpc: "scope_mismatch",
        child: "scope_mismatch",
    }
    assert not snap["items"] and not snap["relations"]


def test_foreign_snapshot_scope_checked_without_preserving_account(tmp_path):
    path = tmp_path / "inventory.json"
    path.write_text(
        json.dumps(
            {
                "account": ACCOUNT,
                "region": REGION,
                "coverage": {DOMAIN: "complete"},
                "items": [
                    {
                        "type": DOMAIN,
                        "id": "demo",
                        "properties": {},
                        "arn": f"arn:aws:es:{REGION}:222222222222:domain/demo",
                    }
                ],
            }
        )
    )
    snap = read_snapshot(path)
    assert "account" not in snap and "region" not in snap and not snap["items"]
    assert snap["coverage"][DOMAIN] == "scope_mismatch"
    assert compare({"n": {"type": DOMAIN}}, snap, {"n": "demo"})[0]["status"] == "unknown"


@pytest.mark.parametrize("region,account", [("us-west-2", ACCOUNT), (REGION, "222222222222")])
def test_sqs_queue_url_is_scoped(monkeypatch, region, account):
    kind = "AWS::SQS::Queue"
    session, sdk = session_for(monkeypatch, kind)
    sdk.list_queues.return_value = {
        "QueueUrls": [f"https://sqs.{region}.amazonaws.com/{account}/q"]
    }
    snap = collect(ACCOUNT, REGION, session=session)
    assert not snap["items"] and snap["coverage"][kind] == "scope_mismatch"


def test_collection_name_must_not_match_an_unrelated_id():
    snap = {
        "items": [{"type": COLLECTION, "id": "sample", "properties": {"name": "other"}}],
        "coverage": {COLLECTION: "complete"},
    }
    nodes = {"n": {"type": COLLECTION, "physical_name": "sample"}}
    assert compare(nodes, snap, {})[0]["status"] == "unknown"
    assert compare(nodes, snap, {"n": "sample"})[0]["status"] == "present"
