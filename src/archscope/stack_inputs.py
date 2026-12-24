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
        parameters, reasons = _filter(stack.get("Parameters", []), declarations, fields)
        skipped = sum(reasons.values())
        return {
            "region": target.region,
            "account_id": target.account,
            "stack_name": stack["StackName"],
            "parameters": parameters,
            "skipped": skipped,
        }


class StackBatch(Connection):
    stacks: list[str] = Field(min_length=1, max_length=200)
    bindings: dict[str, str] = Field(default_factory=dict, max_length=200)
    nested: bool = True


def _reason(field, declaration, row):
    name, value = row["ParameterKey"], row.get("ParameterValue")
    if sensitive_parameter(name) or (declaration and declaration.get("NoEcho", False) is not False):
        return "NoEcho・機密項目"
    if not declaration or not declaration.get("ParameterType"):
        return "AWSのパラメータ定義なし"
    if row.get("ResolvedValue") or declaration["ParameterType"].startswith("AWS::SSM::"):
        return "SSM参照"
    if not isinstance(value, str):
        return "値なし"
    if "{{resolve:" in value.lower() or re.fullmatch(r"\*+", value.strip()):
        return "動的参照・マスク値"
    if field is None:
        return "反映先に同名の対応項目なし"
    if field["type"] != declaration["ParameterType"]:
        return "型が不一致"
    if any(c in value for c in "\r\n\0") or not valid_parameter(field, value):
        return "許可値・形式・長さが不一致"
    return None


def _filter(rows: list, declarations: dict, fields: dict) -> tuple[dict[str, str], dict[str, int]]:
    parameters: dict[str, str] = {}
    reasons: dict[str, int] = {}
    for row in rows:
        name = row["ParameterKey"]
        reason = _reason(fields.get(name), declarations.get(name), row)
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
        else:
            parameters[name] = row["ParameterValue"]
    return parameters, reasons


def schemas(roots):
    result = dict(roots)
    for template in roots.values():
        result.update(template.get("children", {}))
    return result


def _suggest(rows, declarations, templates, child_ids):
    # Never pick a template merely because it appeared first in the previous run.
    matches = []
    for key, template in templates.items():
        fields = template["fields"]
        count = len(_filter(rows, declarations, fields)[0])
        links = sum(key + "/" + child in templates for child in child_ids)
        if count or links:
            matches.append(((links, count), key))
    matches.sort(reverse=True)
    if matches and (len(matches) == 1 or matches[0][0] != matches[1][0]):
        return matches[0][1]
    if child_ids:
        parents = [key for key in templates if "/" not in key]
        if len(parents) == 1:
            return parents[0]
    if len(templates) == 1:
        return next(iter(templates))
    return ""


def _read_tree(client, target: StackBatch, limit: int):
    # One budget per operation, including STS, all descendants and pagination.
    remaining = limit - 1

    def call(method, **kwargs):
        nonlocal remaining
        if remaining <= 0:
            raise HTTPException(
                422, "AWSのAPI上限に達しました。選択数を減らすか上限を増やしてください"
            )
        remaining -= 1
        return method(**kwargs)

    todo = list(dict.fromkeys(target.stacks))
    seen = set()
    parents: dict[str, tuple[str, str]] = {}
    records: dict[str, tuple[str, list, dict, list[str]]] = {}
    warnings = []
    for identity in todo:
        if identity in seen:
            continue
        if len(records) >= 200:
            raise HTTPException(422, "親子を含めて200スタック以内で選択してください")
        try:
            response = call(client.describe_stacks, StackName=identity)
            stacks = response.get("Stacks", [])
            if len(stacks) != 1 or stacks[0]["StackStatus"] == "DELETE_COMPLETE":
                raise ValueError("stack")
            stack = stacks[0]
            name = stack["StackName"]
            arn = stack["StackId"]
            if identity not in (name, arn):
                raise ValueError("stack")
        except (ClientError, ValueError):
            warnings.append(
                f"{identity.split('/')[-2] if '/' in identity else identity} の取得失敗。スタック名・権限を確認してください"
            )
            continue
        seen.update([name, arn])
        try:
            summary = call(client.get_template_summary, StackName=arn)
            declarations = {p["ParameterKey"]: p for p in summary.get("Parameters", [])}
        except ClientError:
            warnings.append(
                f"{name} のテンプレート定義を取得できません。GetTemplateSummary 権限を確認してください"
            )
            declarations = {}
        children: list[str] = []
        records[arn] = (name, stack.get("Parameters", []), declarations, children)
        if not target.nested:
            continue
        page: dict[str, str] = {}
        while True:
            try:
                response = call(client.list_stack_resources, StackName=arn, **page)
            except ClientError:
                warnings.append(
                    f"{name} の子スタック一覧を取得できません。ListStackResources 権限を確認してください"
                )
                break
            for resource in response.get("StackResourceSummaries", []):
                if resource["ResourceType"] != "AWS::CloudFormation::Stack" or resource[
                    "ResourceStatus"
                ] in ("DELETE_COMPLETE", "DELETE_SKIPPED"):
                    continue
                child = resource.get("PhysicalResourceId")
                logical = resource["LogicalResourceId"]
                if not child:
                    warnings.append(f"{name} / {logical} のスタックIDが未確定です")
                    continue
                if child in parents or child == arn:
                    continue
                parents[child] = (arn, logical)
                children.append(logical)
                if child not in seen:
                    todo.append(child)
            if not response.get("NextToken"):
                break
            page = {"NextToken": response["NextToken"]}
    for arn, (name, *_) in records.items():
        if name in parents and arn != name:
            parents[arn] = parents.pop(name)
    return records, parents, warnings, limit - remaining


def batch_inputs(target: StackBatch, roots: dict, limit: int, refresh):
    templates = schemas(roots)
    if not templates or any(
        not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,127}", n) for n in target.stacks
    ):
        raise HTTPException(422, "スタック名と反映先を確認してください")

    def extend(overrides):
        # Recover locally available declarations for pre-nesting histories and newly active stacks.
        extra = schemas(refresh(overrides))
        for key, template in extra.items():
            base = key.partition("/")[0]
            if "/" in key and base in roots and extra[base]["file"] == roots[base]["file"]:
                templates[key] = template

    if any("children" not in root for root in roots.values()):
        extend({})
    if any(k not in target.stacks or v not in templates for k, v in target.bindings.items()):
        raise HTTPException(422, "反映先テンプレートを選び直してください")
    with cloudformation(target, limit, 3) as client:
        records, parents, warnings, calls = _read_tree(client, target, limit)
    # An explicitly selected child can precede its parent in the UI.
    pending = dict(records)
    mapped: dict[str, str] = {}
    items = []
    overrides = {}
    while pending:
        level = [arn for arn in pending if arn not in parents or parents[arn][0] not in pending]
        if not level:
            warnings.append("子スタックの循環を検出したため、以降の取得を停止しました")
            break
        missing: list[str] = []
        for arn in level:
            name, rows, declarations, children = pending.pop(arn)
            parent, logical = parents.get(arn, ("", ""))
            path = mapped.get(parent, "")
            key = target.bindings.get(name, "")
            if not key:
                if parent:
                    key = path + "/" + logical if path else ""
                else:
                    key = _suggest(rows, declarations, templates, children)
            if key not in templates:
                key = ""
            mapped[arn] = key
            fields = templates[key]["fields"] if key else {}
            params, reasons = _filter(rows, declarations, fields)
            if not key:
                count = reasons.pop("反映先に同名の対応項目なし", 0)
                if count:
                    reasons["反映先未確定"] = count
            item = {
                "stack_name": name,
                "root": key,
                "parent": records[parent][0] if parent in records else "",
                "logical": logical,
                "parameters": params,
                "reasons": reasons,
                "skipped": sum(reasons.values()),
            }
            items.append(item)
            if key:
                overrides[key] = {
                    "region": target.region,
                    "account_id": target.account,
                    "stack_name": name,
                    "parameters": params,
                }
                missing.extend(key + "/" + c for c in children if key + "/" + c not in templates)
        if missing:
            extend(overrides)
    return {
        "items": items,
        "warnings": warnings,
        "calls": calls,
        "children": {k: v for k, v in templates.items() if "/" in k and k in overrides},
    }
