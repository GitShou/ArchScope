from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from archscope.aws import collect, compare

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
