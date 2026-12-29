import asyncio
import re
from threading import Event
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError
from fastapi import Request
from fastapi.testclient import TestClient

from archscope.web import create_app

TARGET = {"account": "111111111111", "region": "us-west-2", "profile": "demo"}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "app.yaml").write_text("""Parameters:
  Mode: {Type: String, Default: dev, AllowedValues: [dev, prod]}
  Optional: {Type: String, Default: example}
  Subnets: {Type: 'List<AWS::EC2::Subnet::Id>'}
  Vpc: {Type: 'AWS::EC2::VPC::Id'}
  Hidden: {Type: String, NoEcho: true}
  RemoteHidden: {Type: String}
  DatabasePassword: {Type: String}
  Mask: {Type: String}
  Dynamic: {Type: String}
  Bad: {Type: Number}
  Mismatch: {Type: String}
  WrongChoice: {Type: String, AllowedValues: [a,b]}
  Ssm: {Type: 'AWS::SSM::Parameter::Value<String>'}
Conditions:
  Live: !And
    - !Equals [!Ref Mode, prod]
    - !Equals [!Ref 'AWS::Region', us-west-2]
    - !Equals [!Ref 'AWS::StackName', deployed]
    - !Equals [!Ref 'AWS::AccountId', '111111111111']
    - !Equals [!Ref Optional, '']
Resources:
  LiveBucket: {Type: 'AWS::S3::Bucket', Condition: Live}
""")
    session = Mock()
    factory = Mock(return_value=session)
    monkeypatch.setattr("boto3.Session", factory)
    sts = Mock()
    sts.get_caller_identity.return_value = {"Account": TARGET["account"]}
    cfn = Mock()
    session.client.side_effect = lambda name, **kwargs: {
        "cloudformation": cfn,
        "sts": sts,
    }[name]
    client = TestClient(
        create_app(tmp_path, None, tmp_path / "history.sqlite", 8765, tmp_path),
        base_url="http://127.0.0.1:8765",
    )
    client.headers.update(
        {"x-archscope": re.search('name="session" content="(.*?)"', client.get("/").text)[1]}
    )
    run = client.post("/api/runs").json()["id"]
    (root,) = client.get(f"/api/runs/{run}").json()["cfn"]
    factory.assert_not_called()
    return client, factory, sts, cfn, root, f"/api/runs/{run}/cfn/inputs"


@pytest.mark.parametrize("operation", ["stacks", "inputs", "batch", "manual"])
def test_disconnect_during_login_stops_only_that_request(
    workspace, monkeypatch, profile_verification, operation
):
    client, factory, _sts, cfn, root, inputs = workspace
    url, payload = {
        "stacks": ("/api/cfn/stacks", TARGET),
        "inputs": (inputs, {**TARGET, "root": root, "stack": "demo"}),
        "batch": (inputs.replace("/inputs", "/batch"), {**TARGET, "stacks": ["demo"]}),
        "manual": ("/api/aws/profile-check", TARGET),
    }[operation]
    started = Event()
    disconnected = Event()

    async def receive():
        assert await asyncio.to_thread(started.wait, 3)
        asyncio.get_running_loop().call_soon(disconnected.set)
        return {"type": "http.disconnect"}

    def login(*args, check, **kwargs):
        started.set()
        assert disconnected.wait(3)
        # The CLI may complete just as the browser closes. Keep the check
        # after the login to prevent a subsequent SDK session.
        if operation == "manual":
            check()
        return True

    with monkeypatch.context() as patch:
        profile_verification.side_effect = login
        patch.setattr(Request, "receive", property(lambda _: receive))
        result = client.post(url, json=payload)
        assert result.status_code == 409
    factory.assert_not_called()
    profile_verification.side_effect = None
    cfn.list_stacks.return_value = {}
    assert client.post("/api/cfn/stacks", json=TARGET).status_code == 200
    factory.assert_called_once()


def test_disconnect_during_batch_skips_following_calls(workspace, monkeypatch):
    client, _, _sts, cfn, _, inputs = workspace
    started = Event()
    disconnected = Event()

    async def receive():
        assert await asyncio.to_thread(started.wait, 3)
        asyncio.get_running_loop().call_soon(disconnected.set)
        return {"type": "http.disconnect"}

    def describe(**kwargs):
        started.set()
        assert disconnected.wait(3)
        return {
            "Stacks": [{"StackName": "demo", "StackId": "one", "StackStatus": "CREATE_COMPLETE"}]
        }

    cfn.describe_stacks.side_effect = describe
    monkeypatch.setattr(Request, "receive", property(lambda _: receive))
    result = client.post(
        inputs.replace("/inputs", "/batch"), json={**TARGET, "stacks": ["demo", "other"]}
    )
    assert result.status_code == 409
    cfn.describe_stacks.assert_called_once()
    cfn.get_template_summary.assert_not_called()
    cfn.list_stack_resources.assert_not_called()


def test_stack_preview_and_local_reanalysis(workspace):
    client, factory, _sts, cfn, root, url = workspace
    pairs = {
        "Mode": ("String", "prod"),
        "Optional": ("String", ""),
        "Subnets": ("List<AWS::EC2::Subnet::Id>", "subnet-1,subnet-2"),
        "Vpc": ("AWS::EC2::VPC::Id", "vpc-example"),
        "Hidden": ("String", "private-local"),
        "RemoteHidden": ("String", "private-remote"),
        "DatabasePassword": ("String", "private-password"),
        "Dynamic": ("String", "{{resolve:ssm:private}}"),
        "Mask": ("String", "*****"),
        "Bad": ("Number", "not-a-number"),
        "Mismatch": ("Number", "42"),
        "WrongChoice": ("String", "c"),
        "Ssm": ("AWS::SSM::Parameter::Value<String>", "private-path"),
        "Other": ("String", "private-other"),
    }
    cfn.get_template_summary.return_value = {
        "Parameters": [
            {
                "ParameterKey": k,
                "ParameterType": t,
                "NoEcho": k == "RemoteHidden",
                "DefaultValue": "private-default",
            }
            for k, (t, v) in pairs.items()
        ]
    }
    cfn.describe_stacks.return_value = {
        "Stacks": [
            {
                "StackName": "deployed",
                "StackId": "stack-unique-id",
                "StackStatus": "CREATE_COMPLETE",
                "Outputs": [{"OutputValue": "private-output"}],
                "Parameters": [
                    {"ParameterKey": k, "ParameterValue": v} for k, (t, v) in pairs.items()
                ]
                + [
                    {
                        "ParameterKey": "Optional",
                        "ParameterValue": "private-key",
                        "ResolvedValue": "private-resolved",
                    }
                ],
            }
        ]
    }
    response = client.post(url, json={**TARGET, "root": root, "stack": "deployed"})
    assert response.status_code == 200
    assert "private" not in response.text
    data = response.json()
    assert data.pop("skipped") == 11
    assert data == {
        "stack_name": "deployed",
        "account_id": TARGET["account"],
        "region": "us-west-2",
        "parameters": {
            "Mode": "prod",
            "Optional": "",
            "Subnets": "subnet-1,subnet-2",
            "Vpc": "vpc-example",
        },
    }
    factory.assert_called_once_with(profile_name="demo", region_name="us-west-2")
    cfn.describe_stacks.assert_called_once_with(StackName="deployed")
    cfn.get_template_summary.assert_called_once_with(StackName="stack-unique-id")
    assert len(client.get("/api/runs").json()["runs"]) == 1
    result = client.post("/api/runs", json={"cfn_inputs": {root: data}})
    assert result.status_code == 200
    history = client.get("/api/runs/" + str(result.json()["id"]))
    assert history.json()["nodes"][root + "#LiveBucket"]["state"] == "true"
    assert "vpc-example" not in history.text
    factory.assert_called_once()


def test_stack_list_and_scoping(workspace):
    client, factory, _sts, cfn, root, url = workspace
    page = "/api/cfn/stacks"
    cfn.list_stacks.return_value = {
        "StackSummaries": [
            {"StackName": "deleted", "StackStatus": "DELETE_COMPLETE"},
            {
                "StackName": "live",
                "StackStatus": "UPDATE_COMPLETE",
                "TemplateDescription": "private",
            },
        ],
        "NextToken": "more",
    }
    assert client.post(page, json={**TARGET, "token": "page2"}).json() == {
        "stacks": ["live"],
        "token": "more",
    }
    cfn.list_stacks.assert_called_once_with(NextToken="page2")
    factory.reset_mock()
    assert client.post(url, json={**TARGET, "root": "invalid", "stack": "test"}).status_code == 404
    assert client.post(url, json={**TARGET, "root": root, "stack": ""}).status_code == 422
    assert client.post(page, json={**TARGET, "account": "bad"}).status_code == 422
    assert client.post(page, json=TARGET, headers={"x-archscope": "invalid"}).status_code == 403
    assert client.put("/api/preferences", json={"limit": 1}).status_code == 200
    assert client.post(page, json=TARGET).status_code == 422
    factory.assert_not_called()


def test_wrong_account_and_provider_errors_do_not_expose_values(workspace):
    client, _factory, _sts, cfn, root, url = workspace
    params = {**TARGET, "root": root, "stack": "test"}
    assert client.post(url, json={**params, "account": "222222222222"}).status_code == 422
    cfn.describe_stacks.assert_not_called()
    cfn.describe_stacks.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "private message"}},
        "DescribeStacks",
    )
    response = client.post(url, json=params)
    assert response.status_code == 403 and "private" not in response.text
    cfn.get_template_summary.assert_not_called()


def test_batch_nested_instance_overrides_and_duplicate_selection(workspace, tmp_path):
    client, _factory, _sts, cfn, root, _previous = workspace
    (tmp_path / "app.yaml").write_text("""Parameters:
  Enable: {Type: String, Default: disabled}
Conditions:
  Enabled: !Equals [!Ref Enable, enabled]
Resources:
  First:
    Type: AWS::CloudFormation::Stack
    Condition: Enabled
    Properties: {TemplateURL: child.yaml, Parameters: {Stage: default}}
  Second:
    Type: AWS::CloudFormation::Stack
    Condition: Enabled
    Properties: {TemplateURL: child.yaml, Parameters: {Stage: default}}
""")
    (tmp_path / "child.yaml").write_text("""Parameters:
  Stage: {Type: String}
Conditions:
  Live: !And [!Equals [!Ref Stage, live], !Equals [!Ref 'AWS::StackName', first]]
Resources:
  Store: {Type: 'AWS::S3::Bucket', Condition: Live}
  Inner:
    Type: AWS::CloudFormation::Stack
    Properties:
      TemplateURL: https://example.s3.us-east-1.amazonaws.com/sub/grand.yaml
""")
    (tmp_path / "grand.yaml").write_text("""Parameters:
  Switch: {Type: String, Default: disabled}
Conditions:
  Enabled: !Equals [!Ref Switch, enabled]
Resources:
  Host: {Type: 'AWS::EC2::Instance', Condition: Enabled}
""")
    run = client.post("/api/runs").json()["id"]
    url = f"/api/runs/{run}/cfn/batch"
    assert not client.get(f"/api/runs/{run}").json()["cfn"][root]["children"]
    data = {
        "parent": ("Enable", "enabled"),
        "first": ("Stage", "live"),
        "second": ("Stage", "dev"),
        "grand": ("Switch", "enabled"),
    }

    def describe(StackName):
        name = StackName.removeprefix("id-")
        key, value = data[name]
        return {
            "Stacks": [
                {
                    "StackName": name,
                    "StackId": "id-" + name,
                    "StackStatus": "CREATE_COMPLETE",
                    "Parameters": [{"ParameterKey": key, "ParameterValue": value}],
                }
            ]
        }

    def summary(StackName):
        return {"Parameters": [{"ParameterKey": data[StackName[3:]][0], "ParameterType": "String"}]}

    def child(name, logical):
        return {
            "ResourceType": "AWS::CloudFormation::Stack",
            "PhysicalResourceId": "id-" + name,
            "LogicalResourceId": logical,
            "ResourceStatus": "CREATE_COMPLETE",
        }

    def children(StackName, NextToken=None):
        if StackName == "id-parent":
            if NextToken:
                return {"StackResourceSummaries": [child("second", "Second")]}
            return {"StackResourceSummaries": [child("first", "First")], "NextToken": "more"}
        if StackName == "id-first":
            return {"StackResourceSummaries": [child("grand", "Inner")]}
        return {"StackResourceSummaries": []}

    cfn.describe_stacks.side_effect = describe
    cfn.get_template_summary.side_effect = summary
    cfn.list_stack_resources.side_effect = children
    response = client.post(url, json={**TARGET, "stacks": ["first", "parent", "parent"]})
    assert response.status_code == 200
    result = response.json()
    assert result["calls"] == 14 and cfn.describe_stacks.call_count == 4
    rematched = client.post(
        url.replace("/batch", "/rematch"),
        json={"preview_id": result["preview_id"], "bindings": {"parent": root}},
    )
    assert rematched.json() == result
    assert cfn.list_stack_resources.call_count == 5
    items = {item["root"]: item for item in result["items"]}
    assert set(items) == {root, root + "/First", root + "/Second", root + "/First/Inner"}
    assert items[root + "/First"]["parameters"] == {"Stage": "live"}
    assert items[root + "/Second"]["parameters"] == {"Stage": "dev"}
    inputs = {
        k: {
            "stack_name": v["stack_name"],
            "parameters": v["parameters"],
            "account_id": TARGET["account"],
            "region": TARGET["region"],
        }
        for k, v in items.items()
    }
    after = client.post("/api/runs", json={"cfn_inputs": inputs}).json()["id"]
    graph = client.get(f"/api/runs/{after}").json()
    assert graph["nodes"][root + "/First#Store"]["state"] == "true"
    assert graph["nodes"][root + "/Second#Store"]["state"] == "false"
    assert graph["nodes"][root + "/First/Inner#Host"]["state"] == "true"
    assert "live" not in str(graph["cfn"])
    assert root + "/Second" in graph["cfn"][root]["children"]
    assert cfn.describe_stacks.call_count == 4


def test_batch_exclusion_reasons_and_per_operation_limit(workspace):
    client, _factory, _sts, cfn, root, original = workspace
    url = original.replace("/inputs", "/batch")
    payload = {**TARGET, "stacks": ["site"], "nested": False}
    rows = [
        {"ParameterKey": "Mode", "ParameterValue": "prod", "ResolvedValue": ""},
        {"ParameterKey": "RemoteHidden", "ParameterValue": "private"},
        {"ParameterKey": "Unknown", "ParameterValue": "private"},
        {"ParameterKey": "WrongChoice", "ParameterValue": "private"},
        {"ParameterKey": "Mismatch", "ParameterValue": "private"},
    ]
    cfn.describe_stacks.return_value = {
        "Stacks": [
            {
                "StackName": "site",
                "StackId": "site-id",
                "StackStatus": "CREATE_COMPLETE",
                "Parameters": rows,
            }
        ]
    }
    cfn.get_template_summary.return_value = {
        "Parameters": [
            {
                "ParameterKey": r["ParameterKey"],
                "NoEcho": r["ParameterKey"] == "RemoteHidden",
                "ParameterType": "Number" if r["ParameterKey"] == "Mismatch" else "String",
            }
            for r in rows
        ]
    }
    res = client.post(url, json=payload)
    assert "private" not in res.text
    item = res.json()["items"][0]
    assert item["parameters"] == {"Mode": "prod"}
    assert item["skipped"] == 4 and len(item["reasons"]) == 4
    assert item["root"] == root
    cfn.list_stack_resources.assert_not_called()
    client.put("/api/preferences", json={"limit": 3})
    assert client.post(url, json={**payload, "nested": True}).status_code == 422
    cfn.list_stack_resources.assert_not_called()
    assert client.post(url, json={**payload, "bindings": {"site": "missing"}}).status_code == 422
    assert client.post(url, json={**payload, "stacks": []}).status_code == 422


def test_child_listing_stops_on_repeated_token_and_continues_other_stacks(workspace):
    client, _factory, _sts, cfn, _, original = workspace
    client.put("/api/preferences", json={"limit": 10})
    cfn.describe_stacks.side_effect = lambda StackName: {
        "Stacks": [
            {"StackName": StackName, "StackId": "id-" + StackName, "StackStatus": "CREATE_COMPLETE"}
        ]
    }
    cfn.get_template_summary.return_value = {"Parameters": []}
    cfn.list_stack_resources.side_effect = lambda StackName, **kw: {
        "StackResourceSummaries": [],
        **({"NextToken": "repeated"} if StackName == "id-first" else {}),
    }
    response = client.post(
        original.replace("/inputs", "/batch"), json={**TARGET, "stacks": ["first", "second"]}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["calls"] == 8 and cfn.list_stack_resources.call_count == 3
    assert [item["stack_name"] for item in data["items"]] == ["first", "second"]
    assert len(data["warnings"]) == 1 and "first" in data["warnings"][0]
    assert "repeated" not in response.text


def test_rematch_ambiguous_stacks_without_aws(workspace, tmp_path):
    client, factory, sts, cfn, _, original = workspace
    (tmp_path / "other.yaml").write_text("""Parameters:
  Mode: {Type: String}
  RemoteHidden: {Type: String}
Resources:
  Store: {Type: 'AWS::S3::Bucket'}
""")
    run = client.post("/api/runs").json()["id"]
    url = f"/api/runs/{run}/cfn"
    templates = client.get(f"/api/runs/{run}").json()["cfn"]
    app, other = sorted(templates, key=lambda k: templates[k]["file"])
    cfn.describe_stacks.side_effect = lambda StackName: {
        "Stacks": [
            {
                "StackName": StackName,
                "StackId": "id-" + StackName,
                "StackStatus": "CREATE_COMPLETE",
                "Parameters": [
                    {
                        "ParameterKey": "Mode",
                        "ParameterValue": "prod" if StackName == "one" else "dev",
                    },
                    {"ParameterKey": "RemoteHidden", "ParameterValue": "private-remote"},
                ],
            }
        ]
    }
    cfn.get_template_summary.return_value = {
        "Parameters": [
            {"ParameterKey": "Mode", "ParameterType": "String", "DefaultValue": "private-default"},
            {"ParameterKey": "RemoteHidden", "ParameterType": "String", "NoEcho": True},
        ]
    }
    data = client.post(
        url + "/batch", json={**TARGET, "stacks": ["one", "two"], "nested": False}
    ).json()
    assert all(not item["root"] and not item["parameters"] for item in data["items"])
    key = {"preview_id": data["preview_id"]}

    def rematch(bindings):
        response = client.post(url + "/rematch", json={**key, "bindings": bindings})
        assert "private" not in response.text
        return response

    first = rematch({"one": app}).json()
    assert first["items"][0]["parameters"] == {"Mode": "prod"}
    assert first["items"][1] == data["items"][1]
    assert rematch({"missing": other}).status_code == 422
    assert rematch({"one": "unknown"}).status_code == 422
    assert (
        client.post(
            original.replace("/inputs", "/rematch"), json={**key, "bindings": {}}
        ).status_code
        == 410
    )
    second = rematch({"one": app, "two": other}).json()
    assert second["items"][0] == first["items"][0]
    assert second["items"][1]["root"] == other
    assert second["items"][1]["parameters"] == {"Mode": "dev"}
    assert second["items"][1]["reasons"] == {"NoEcho・機密項目": 1}
    assert rematch({}).json() == data
    assert client.post(url + "/discard", json=key).status_code == 200
    assert rematch({}).status_code == 410
    factory.assert_called_once()
    sts.get_caller_identity.assert_called_once()
    assert cfn.describe_stacks.call_count == cfn.get_template_summary.call_count == 2
