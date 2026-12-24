from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from archscope.aws import collect, compare
from archscope.catalog import SOURCES

account = "111111111111"
kind = "AWS::EC2::Instance"


def make():
    session = Mock()
    api = session.client.return_value
    api.get_caller_identity.return_value = {"Account": account}
    api.describe_instances.side_effect = [
        {
            "Reservations": [{"Instances": [{"InstanceId": "i-1", "Tags": ["secret"]}]}],
            "NextToken": "second",
        },
        {"Reservations": []},
    ]
    api.describe_vpcs.return_value = {"Vpcs": []}
    api.describe_subnets.return_value = {"Subnets": []}
    api.describe_security_groups.return_value = {"SecurityGroups": []}
    api.describe_load_balancers.side_effect = [
        {"LoadBalancers": [], "NextMarker": "after"},
        {"LoadBalancers": []},
    ]
    api.describe_target_groups.return_value = {
        "TargetGroups": [{"TargetGroupArn": "tg", "TargetType": "instance"}]
    }
    api.describe_target_health.return_value = {
        "TargetHealthDescriptions": [{"Target": {"Id": "i-1", "Port": 8080}}]
    }
    api.describe_auto_scaling_groups.return_value = {"AutoScalingGroups": []}
    api.describe_db_instances.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied"}}, "DescribeDBInstances"
    )
    return session, api


def test_inventory():
    session, api = make()
    snap = collect(account, "ap-northeast-1", session=session)
    api.describe_instances.assert_called_with(NextToken="second")
    api.describe_load_balancers.assert_called_with(Marker="after")
    assert "secret" not in str(snap)
    assert snap["registrations"][0]["kind"] == "registered"
    nodes = {k: {"type": kind} for k in "abc"}
    nodes["d"] = {"type": "AWS::RDS::DBInstance"}
    assert [x["status"] for x in compare(nodes, snap, {"a": "i-1", "b": "i-2", "d": "db"})] == [
        "present",
        "not_found",
        "unknown",
        "unknown",
    ]


def test_limit():
    session, api = make()
    snap = collect(account, "ap-northeast-1", limit=2, session=session)
    assert snap["calls"] == 2
    assert compare({"test": {"type": kind}}, snap, {"test": "i-2"})[0]["status"] == "unknown"
    api.describe_vpcs.assert_not_called()


def test_wrong_account():
    session, api = make()
    with pytest.raises(ValueError):
        collect("222222222222", "ap-northeast-1", session=session)
    api.describe_instances.assert_not_called()


def instance_page(size, token=None):
    row = {"InstanceId": "i-1", "InstanceType": size}
    page = {"Reservations": [{"Instances": [row]}]}
    if token:
        page["NextToken"] = token
    return page


@pytest.mark.parametrize("region,size", [("us-east-1", "small"), ("us-west-2", "large")])
def test_repeated_inventory_page_within_one_target(region, size):
    session, api = make()
    api.describe_instances.side_effect = [instance_page(size, "next"), instance_page(size)]
    snap = collect(account, region, session=session)
    nodes = {"a": {"type": kind}, "b": {"type": kind}}
    rows = compare(nodes, snap, {"a": "i-1", "b": "i-2"})
    assert [row["status"] for row in rows] == ["present", "not_found"]
    assert [i["properties"] for i in snap["items"] if i["type"] == kind] == [{"InstanceType": size}]
    assert not any(i["type"] == kind for i in snap["unmanaged_candidates"])
    compare(nodes, snap, {})
    assert [i for i in snap["unmanaged_candidates"] if i["type"] == kind] == [
        {"type": kind, "id": "i-1"}
    ]


def test_conflicting_inventory_pages_cannot_prove_absence_or_drift():
    session, api = make()
    api.describe_instances.side_effect = [
        instance_page("small", "next"),
        instance_page("large", "last"),
        instance_page("small"),
    ]
    snap = collect(account, "us-east-1", session=session)
    node = {"type": kind, "expected": {"InstanceType": "small"}}
    row, missing = compare({"a": node, "b": node}, snap, {"a": "i-1", "b": "i-2"})
    assert row["status"] == missing["status"] == "unknown"
    assert not row["changes"]
    assert snap["coverage"][kind] == "conflicting_items"
    assert not any(i["type"] == kind for i in snap["unmanaged_candidates"])


def test_late_inventory_error_preserves_unique_rows_without_proving_absence():
    session, api = make()
    api.describe_instances.side_effect = [
        instance_page("small", "next"),
        instance_page("small", "last"),
        ClientError({"Error": {"Code": "AccessDenied"}}, "DescribeInstances"),
    ]
    snap = collect(account, "us-east-1", session=session)
    nodes = {"a": {"type": kind}, "b": {"type": kind}}
    rows = compare(nodes, snap, {"a": "i-1", "b": "i-2"})
    assert [row["status"] for row in rows] == ["present", "unknown"]
    assert snap["coverage"][kind] == "ClientError"


@pytest.mark.parametrize("ids", [("i-1", "i-1"), ("i-1", "i-2", "i-1"), ("i-2", "i-1")])
def test_stack_pagination_never_picks_a_conflicting_binding(monkeypatch, ids):
    monkeypatch.setattr("archscope.aws.SOURCES", {kind: SOURCES[kind]})
    session, api = make()
    api.describe_instances.side_effect = [
        {"Reservations": [{"Instances": [{"InstanceId": f"i-{n}"} for n in (1, 2, 3)]}]}
    ]
    pages = []
    for n, physical in enumerate(ids):
        rows = [
            {"LogicalResourceId": name, "ResourceType": kind, "PhysicalResourceId": value}
            for name, value in (("Data", physical), ("Other", "i-3"))
        ]
        page = {"StackResourceSummaries": rows}
        if n < len(ids) - 1:
            page["NextToken"] = str(n)
        pages.append(page)
    api.list_stack_resources.side_effect = pages
    snap = collect(account, "us-east-1", session=session, stacks=["test"])
    nodes = {key: {"stack_id": "s", "logical_id": key, "type": kind} for key in ("Data", "Other")}
    nodes["Data"]["physical_name"] = "i-1"
    data, other = compare(nodes, snap, {}, {"s": "test"})
    assert other["via"] == "stack" and other["id"] == "i-3"
    if len(set(ids)) == 1:
        assert data["via"] == "stack" and data["id"] == "i-1"
        assert "stack:test" not in snap["coverage"]
    else:
        assert data["status"] == "unknown"
        assert snap["coverage"]["stack:test"] == "conflicting_items"
        assert compare(nodes, snap, {"Data": "i-2"}, {"s": "test"})[0]["via"] == "manual"


def test_stack_conflict_survives_failure_on_later_page(monkeypatch):
    bucket = "AWS::S3::Bucket"
    monkeypatch.setattr("archscope.aws.SOURCES", {bucket: SOURCES[bucket]})
    session, api = make()
    names = ("first-bucket", "second-bucket")
    api.list_buckets.return_value = {"Buckets": [{"Name": name} for name in names]}
    api.list_stack_resources.side_effect = [
        *(
            {
                "StackResourceSummaries": [
                    {
                        "LogicalResourceId": "Data",
                        "ResourceType": bucket,
                        "PhysicalResourceId": name,
                    }
                ],
                "NextToken": name,
            }
            for name in names
        ),
        ClientError({"Error": {"Code": "AccessDenied"}}, "ListStackResources"),
    ]
    snap = collect(account, "us-east-1", session=session, stacks=["test"])
    nodes = {
        "n": {"stack_id": "s", "logical_id": "Data", "type": bucket, "physical_name": names[0]}
    }
    assert snap["coverage"]["stack:test"] != "complete"
    assert compare(nodes, snap, {}, {"s": "test"})[0]["status"] == "unknown"
    manual = compare(nodes, snap, {"n": names[1]}, {"s": "test"})[0]
    assert manual["via"] == "manual" and manual["status"] == "present"


@pytest.mark.parametrize("running", [1, 2])
def test_ecs_detail_conflict_applies_across_service_pages(monkeypatch, running):
    service = "AWS::ECS::Service"
    kinds = ("AWS::ECS::Cluster", service)
    monkeypatch.setattr("archscope.aws.SOURCES", {k: SOURCES[k] for k in kinds})
    session, api = make()
    arn = "arn:aws:ecs:example:service/site/one"
    other = "arn:aws:ecs:example:service/site/two"
    api.list_clusters.return_value = {"clusterArns": ["site"]}
    api.list_services.side_effect = [
        {"serviceArns": [arn, other], "nextToken": "second"},
        {"serviceArns": [arn], "nextToken": "last"},
        {"serviceArns": [arn]},
    ]
    first = {"serviceArn": arn, "runningCount": 1}
    api.describe_services.side_effect = [
        {"services": [first, {"serviceArn": other, "runningCount": 3}]},
        {"services": [first, {**first, "runningCount": running}]},
        {"services": [first]},
    ]
    snap = collect(account, "us-east-1", session=session)
    nodes = {"a": {"type": service}, "b": {"type": service}}
    one, two = compare(nodes, snap, {"a": arn, "b": other})
    assert two["status"] == "present"
    assert one["status"] == ("present" if running == 1 else "unknown")
    assert (snap["coverage"][service] == "complete") == (running == 1)


@pytest.mark.parametrize("running", [1, 2])
def test_ecs_duplicate_details_are_compared_by_identity(monkeypatch, running):
    service = "AWS::ECS::Service"
    kinds = ("AWS::ECS::Cluster", service)
    monkeypatch.setattr("archscope.aws.SOURCES", {k: SOURCES[k] for k in kinds})
    session, api = make()
    arn = "arn:aws:ecs:example:service/site/one"
    api.list_clusters.return_value = {"clusterArns": ["site"]}
    api.list_services.return_value = {"serviceArns": [arn]}
    api.describe_services.return_value = {
        "services": [{"serviceArn": arn, "runningCount": n} for n in (1, running, 1)]
    }
    snap = collect(account, "us-east-1", session=session)
    services = [item for item in snap["items"] if item["type"] == service]
    if running == 1:
        assert snap["coverage"][service] == "complete"
        assert [item["id"] for item in services] == [arn]
    else:
        assert snap["coverage"][service] != "complete"
        assert services == []


@pytest.mark.parametrize("count,missing", [(10, None), (11, None), (11, 2)])
def test_ecs_detail_batches_preserve_identity_and_leave_room_for_next_kind(
    monkeypatch, count, missing
):
    service = "AWS::ECS::Service"
    kinds = ("AWS::ECS::Cluster", service, kind)
    monkeypatch.setattr("archscope.aws.SOURCES", {k: SOURCES[k] for k in kinds})
    session, api = make()
    arns = [f"arn:aws:ecs:example:service/site/{i}" for i in range(count)]
    api.list_clusters.return_value = {"clusterArns": ["site"]}
    api.list_services.return_value = {"serviceArns": arns}

    def describe(cluster, services):
        assert cluster == "site" and 1 <= len(services) <= 10
        return {
            "services": [
                {"serviceArn": arn, "runningCount": arns.index(arn)}
                for arn in reversed(services)
                if arns.index(arn) != missing
            ],
            "failures": [{"arn": arns[missing]}]
            if missing is not None and arns[missing] in services
            else [],
        }

    api.describe_services.side_effect = describe
    batches = (count + 9) // 10
    snap = collect(account, "us-east-1", limit=5 + batches, session=session)
    assert api.describe_services.call_count == batches
    assert snap["coverage"][kind] == "complete"
    assert snap["coverage"][service] == ("complete" if missing is None else "partial")
    assert [
        (i["id"], i["properties"]["runningCount"]) for i in snap["items"] if i["type"] == service
    ] == [(arn, n) for n, arn in enumerate(arns) if n != missing]
