"""Read a selected stack on explicit request. Never expose the raw AWS response."""

import re
from contextlib import contextmanager

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .aws import ERRORS
from .cfn import sensitive_parameter, valid_parameter
from .cloud import Target


class Connection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    account: str
    region: str
    profile: str = Field(default="", max_length=256)


class StackPage(Connection):
    token: str | None = Field(default=None, max_length=1024)


class StackRequest(Connection):
    root: str = Field(min_length=1, max_length=512)
    stack: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9-]{0,127}$")


@contextmanager
def cloudformation(target: Connection, limit: int, calls: int):
    Target(account=target.account, region=target.region).validate_target()
    if limit < calls:
        raise HTTPException(422, f"AWS・AI 設定のAPI上限を {calls} 以上にしてください")
    config = Config(
        retries={"total_max_attempts": 1},
        connect_timeout=4,
        read_timeout=12,
        ignore_configured_endpoint_urls=True,
    )
    try:
        session = boto3.Session(profile_name=target.profile or None, region_name=target.region)
        sts = session.client("sts", region_name=target.region, config=config)
        if sts.get_caller_identity().get("Account") != target.account:
            raise HTTPException(422, "認証先と指定のAWSアカウントが一致しません")
        yield session.client("cloudformation", region_name=target.region, config=config)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code == "ValidationError":
            raise HTTPException(
                422, "スタック名、リージョン、スタックの状態を確認してください"
            ) from None
        if code in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation"):
            raise HTTPException(403, "CloudFormation の読み取り権限を確認してください") from None
        raise HTTPException(
            502, "AWSから取得できませんでした。認証と接続先を確認してください"
        ) from None
    except (*ERRORS, ValueError, OSError, KeyError, TypeError) as exc:
        raise HTTPException(
            502, "AWSのプロファイル、認証の有効期限、接続先を確認してください"
        ) from exc


def stack_page(target: StackPage, limit: int):
    with cloudformation(target, limit, 2) as client:
        page = client.list_stacks(**({"NextToken": target.token} if target.token else {}))
        return {
            "stacks": sorted(
                {
                    row["StackName"]
                    for row in page.get("StackSummaries", [])
                    if row["StackStatus"] != "DELETE_COMPLETE"
                }
            ),
            "token": page.get("NextToken"),
        }


def stack_inputs(target: StackRequest, fields: dict, limit: int):
    with cloudformation(target, limit, 3) as client:
        rows = client.describe_stacks(StackName=target.stack).get("Stacks", [])
        if (
            len(rows) != 1
            or rows[0]["StackName"] != target.stack
            or rows[0]["StackStatus"] == "DELETE_COMPLETE"
        ):
            raise HTTPException(422, "対象スタックを確認できませんでした")
        stack = rows[0]
        # The deployed declaration can be different from the local template.
        summary = client.get_template_summary(StackName=stack["StackId"])
        declarations = {p["ParameterKey"]: p for p in summary.get("Parameters", [])}
        parameters: dict[str, str] = {}
        skipped = 0
        for row in stack.get("Parameters", []):
            name = row["ParameterKey"]
            value = row.get("ParameterValue")
            remote = declarations.get(name)
            if (
                not remote
                or remote.get("NoEcho", False) is not False
                or sensitive_parameter(name)
                or name not in fields
                or fields[name]["type"] != remote.get("ParameterType")
                or not valid_parameter(fields[name], value)
                or "ResolvedValue" in row
                or "{{resolve:" in value.lower()
                or re.fullmatch(r"\*+", value.strip())
                or any(c in value for c in "\r\n\0")
            ):
                skipped += 1
                continue
            parameters[name] = value
        return {
            "region": target.region,
            "account_id": target.account,
            "stack_name": stack["StackName"],
            "parameters": parameters,
            "skipped": skipped,
        }
