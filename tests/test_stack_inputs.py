import re
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError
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
