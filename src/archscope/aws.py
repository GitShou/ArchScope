"""Explicitly scoped, read-only AWS inventory. Project files never enable connections."""

import json
from datetime import UTC, datetime
from itertools import batched

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from .catalog import SOURCES, pagination
from .connections import MAX_API_CALLS, valid_account, valid_target
from .mapping import normalize_inventory

PARENTS = {
    "AWS::Cognito::UserPoolClient": ("AWS::Cognito::UserPool", "UserPoolId"),
    "AWS::ECS::Service": ("AWS::ECS::Cluster", "cluster"),
    "AWS::EKS::Nodegroup": ("AWS::EKS::Cluster", "clusterName"),
    "AWS::Events::Rule": ("AWS::Events::EventBus", "EventBusName"),
}
PARAMS = {
    "list_user_pools": {"MaxResults": 60},
    "list_identity_pools": {"MaxResults": 60},
    "list_queues": {"MaxResults": 1000},
    "list_policies": {"Scope": "Local"},
}


def next_page_token(page: dict, seen: set[str], outgoing: str = "NextToken") -> str | None:
    token = page.get(outgoing)
    if not token:
        if page.get("IsTruncated"):
            raise ValueError("missing token")
        return None
    if not isinstance(token, str) or token in seen:
        raise ValueError("pagination loop")
    seen.add(token)
    return token


def read_pages(call, service, method, params):
    incoming, outgoing = pagination(service, method)
    seen = set()
    while True:
        page = call(service, method, **params)
        if service == "cloudfront":
            page = page["DistributionList"]
        yield page
        token = next_page_token(page, seen, outgoing)
        if not token:
            break
        params = {**params, incoming: token}


def project(kind, row, key, attrs, method, parent):
    if key == ".":
        row = {".": row}
    identity = row[key]
    if not isinstance(identity, str) or not identity:
        raise ValueError("invalid id")
    if kind == "AWS::EKS::Nodegroup":
        identity = parent + ":" + identity
    props = {k: row[k] for k in attrs if isinstance(row.get(k), (str, int, float))}
    if kind == "AWS::EC2::Instance" and "AvailabilityZone" in row.get("Placement", {}):
        props["AvailabilityZone"] = row["Placement"]["AvailabilityZone"]
    item = {"type": kind, "id": identity, "api": method, "properties": props}
    if parent:
        item["parent"] = parent
    for k, v in row.items():
        if (
            k.lower().endswith("arn")
            and isinstance(v, str)
            and v.startswith("arn:")
            and k not in {"RoleArn", "KmsKeyArn", "MasterUserSecretArn", "TargetArn", "SourceArn"}
            and k in ARN_KEYS
        ):
            item["arn"] = v
    tags = row.get("Tags", row.get("TagList", []))
    if isinstance(tags, list):
        safe = {
            t["Key"]: t.get("Value")
            for t in tags
            if isinstance(t, dict)
            and t.get("Key")
            in {"Name", "aws:cloudformation:stack-name", "aws:cloudformation:logical-id"}
            and isinstance(t.get("Value"), str)
        }
        if safe:
            item["tags"] = safe
    return item


ARN_KEYS = {
    "Arn",
    "ARN",
    "arn",
    "DBInstanceArn",
    "DBClusterArn",
    "DBProxyArn",
    "LoadBalancerArn",
    "TargetGroupArn",
    "FunctionArn",
    "repositoryArn",
    "TopicArn",
    "AlarmArn",
    "DashboardArn",
    "logGroupArn",
    "AutoScalingGroupARN",
    "FileSystemArn",
    "TransitGatewayArn",
}


def _ecs_services(
    result, call, cluster: str, rows: list[str], conflicts: set[tuple[str, str]]
) -> bool:
    """DescribeServices can reorder results and return failures alongside valid services."""
    complete = True
    for batch in batched(dict.fromkeys(rows), 10):
        reply = call("ecs", "describe_services", cluster=cluster, services=list(batch))
        if reply.get("failures"):
            complete = False
        details: dict[str, dict] = {}
        for service in reply.get("services", []):
            arn = service.get("serviceArn")
            if arn in batch and details.setdefault(arn, service) != service:
                conflicts.add(("AWS::ECS::Service", arn))
        for arn in batch:
            detail = details.get(arn)
            if not detail or ("AWS::ECS::Service", arn) in conflicts:
                complete = False
                continue
            item = project("AWS::ECS::Service", arn, ".", (), "list_services", cluster)
            for name in ("launchType", "desiredCount", "runningCount", "platformVersion"):
                if name in detail:
                    item["properties"][name] = detail[name]
            if any(
                x.get("capacityProvider", "").startswith("FARGATE")
                for x in detail.get("capacityProviderStrategy", [])
            ):
                item["properties"]["capacityProvider"] = "FARGATE"
            result["items"].append(item)
    return complete


def fetch_kind(result, call, kind, conflicts):
    service, method, field, key, attrs = SOURCES[kind]
    params = PARAMS.get(method, {})
    if service == "cloudwatch" and method == "describe_alarms":
        params = {"AlarmTypes": ["CompositeAlarm" if field == "CompositeAlarms" else "MetricAlarm"]}
    if service == "s3":
        params = {"BucketRegion": result["region"], "MaxBuckets": 1000}
    parents = [None]
    complete = True
    if kind in PARENTS:
        p, arg = PARENTS[kind]
        parents = list(dict.fromkeys(i["id"] for i in result["items"] if i["type"] == p))
        complete = result["coverage"].get(p) == "complete"
    for parent in parents:
        args = {**params, arg: parent} if parent else params
        for page in read_pages(call, service, method, args):
            rows = page.get(field.split(".")[-1])
            if rows is None and (
                page.get("Quantity") == 0 or method == "list_queues" and isinstance(page, dict)
            ):
                rows = []
            if not isinstance(rows, list):
                raise TypeError("incomplete page")
            if service == "ecs" and parent:
                if not _ecs_services(result, call, parent, rows, conflicts):
                    complete = False
                continue
            if field == "Reservations":
                rows = [x for r in rows for x in r["Instances"]]
            for row in rows:
                if method in {"describe_db_instances", "describe_db_clusters"}:
                    engine = row.get("Engine", "")
                    if (
                        engine == "neptune"
                        or engine
                        and (engine == "docdb") != (service == "docdb")
                    ):
                        continue
                result["items"].append(project(kind, row, key, attrs, method, parent))
    return "complete" if complete else "partial"


ERRORS = (BotoCoreError, ClientError, TimeoutError)


def account_mismatch(error: Exception) -> bool:
    return isinstance(error, ValueError) and error.args == ("account mismatch",)


def collect(
    account, region, profile=None, limit=MAX_API_CALLS, session=None, *, stacks=(), progress=None
):
    if not valid_target(account, region, limit):
        raise ValueError("scope")
    session = session or boto3.Session(profile_name=profile, region_name=region)
    config = Config(
        retries={"total_max_attempts": 1},
        connect_timeout=4,
        read_timeout=12,
        ignore_configured_endpoint_urls=True,
    )
    clients = {}
    result = {
        "account": account,
        "region": region,
        "timestamp": datetime.now(UTC).isoformat(),
        "items": [],
        "coverage": {},
        "registrations": [],
        "calls": 0,
    }

    def call(service, method, **kwargs):
        if progress is not None:
            progress.check()
            progress.stage = f"AWS {service} ・ {result['calls'] + 1} / {limit}"
        if result["calls"] >= limit:
            raise TimeoutError("limit")
        if service not in clients:
            clients[service] = session.client(service, region_name=region, config=config)
            if progress is not None:
                progress.check()
        result["calls"] += 1
        return getattr(clients[service], method)(**kwargs)

    identity = call("sts", "get_caller_identity")
    if not isinstance(identity, dict) or not valid_account(identity.get("Account")):
        raise ValueError("invalid identity")
    if identity["Account"] != account:
        raise ValueError("account mismatch")
    conflicts = set()
    for kind in SOURCES:
        try:
            result["coverage"][kind] = fetch_kind(result, call, kind, conflicts)
        except (*ERRORS, KeyError, TypeError, ValueError, AttributeError) as error:
            result["coverage"][kind] = type(error).__name__
    normalize_inventory(result, conflicts)
    if stacks:
        result["stacks"] = {}
        for stack in sorted(set(stacks)):
            try:
                entries = {}
                for page in read_pages(
                    call, "cloudformation", "list_stack_resources", {"StackName": stack}
                ):
                    for row in page["StackResourceSummaries"]:
                        if (
                            row.get("PhysicalResourceId")
                            and row.get("ResourceStatus") != "DELETE_COMPLETE"
                        ):
                            logical = row["LogicalResourceId"]
                            resource = [row["ResourceType"], row["PhysicalResourceId"]]
                            if entries.setdefault(logical, resource) != resource:
                                # Keep a conflict marker even if a later page repeats the first ID.
                                entries[logical] = None
                                result["coverage"]["stack:" + stack] = "conflicting_items"
                result["stacks"][stack] = entries
            except (*ERRORS, KeyError, TypeError, ValueError, AttributeError):
                # Discard partial bindings but retain conflicts to prevent name fallback.
                if blocked := {key: None for key, value in entries.items() if value is None}:
                    result["stacks"][stack] = blocked
                result["coverage"]["stack:" + stack] = "partial"
    for item in result["items"]:
        if (
            item["api"] != "describe_target_groups"
            or item["properties"].get("TargetType") != "instance"
        ):
            continue
        try:
            page = call("elbv2", "describe_target_health", TargetGroupArn=item["id"])
            for member in page["TargetHealthDescriptions"]:
                result["registrations"].append(
                    {
                        "group": item["id"],
                        "instance": member["Target"]["Id"],
                        "port": member["Target"].get("Port"),
                        "kind": "registered",
                    }
                )
        except (*ERRORS, KeyError) as error:
            result["coverage"]["targets:" + item["id"]] = type(error).__name__
    return result


def compare(nodes, snapshot, mapping, bindings=None, plan=None):
    from .mapping import correlate, instances

    rows = []
    nodes = {k: n for k, n in nodes.items() if not n["type"].startswith("CI::")}
    if not isinstance(mapping, dict) or set(mapping) - nodes.keys():
        raise ValueError("unknown mapping")
    nodes, mapping, owners = instances(nodes, mapping, plan)
    groups = {}
    for key, identity, via, actual, candidates in correlate(
        nodes, snapshot, mapping, bindings, plan, owners
    ):
        node = nodes[key]
        kind = node["type"]
        if actual:
            status = "present"
        elif (
            identity
            and not identity.startswith("arn:")
            and via == "manual"
            and snapshot["coverage"].get(kind) == "complete"
        ):
            status = "not_found"
        else:
            status = "unknown"
        changes = {}
        if actual:
            for field, value in node.get("expected", {}).items():
                props = actual["properties"]
                if field in props and props[field] != value:
                    changes[field] = {"design": value, "actual": props[field]}
            if changes:
                status = "changed"
        rows.append(
            {
                "node": key,
                "id": actual["id"] if actual else identity,
                "via": via,
                "candidates": candidates,
                "status": status,
                "changes": changes,
            }
        )
        if key in owners:
            if "tf_instance_id" in node:
                rows[-1]["tf_instance_id"] = node["tf_instance_id"]
            parent = owners[key]
            entry = rows.pop()
            if parent not in groups:
                groups[parent] = {
                    "node": parent,
                    "id": None,
                    "via": "plan_instances",
                    "status": "unknown",
                    "candidates": [],
                    "changes": {},
                    "instances": [],
                }
                rows.append(groups[parent])
            entry.pop("node")
            groups[parent]["instances"].append(entry)
    return rows


def read_snapshot(path):
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise TypeError("snapshot")
    snap = raw.get("inventory", raw)
    if (
        not isinstance(snap, dict)
        or not isinstance(snap.get("items"), list)
        or not isinstance(snap.get("coverage"), dict)
    ):
        raise TypeError("snapshot")
    seen = set()
    items = []
    for item in snap["items"]:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("type"), str)
            or item["type"] not in SOURCES
            or not isinstance(item.get("id"), str)
            or not isinstance(item.get("properties"), dict)
        ):
            raise ValueError("item")
        key = (item["type"], item["id"])
        if key in seen:
            raise ValueError("duplicate")
        seen.add(key)
        fields = SOURCES[item["type"]][-1]
        if item["type"] == "AWS::EC2::Instance":
            fields += ("AvailabilityZone",)
        if item["type"] == "AWS::ECS::Service":
            fields += (
                "launchType",
                "desiredCount",
                "runningCount",
                "platformVersion",
                "capacityProvider",
            )
        props = {
            k: v
            for k, v in item["properties"].items()
            if k in fields and isinstance(v, (str, int, float))
        }
        clean = {"type": key[0], "id": key[1], "properties": props}
        if isinstance(item.get("arn"), str) and item["arn"].startswith("arn:"):
            clean["arn"] = item["arn"]
        items.append(clean)
    return {
        "items": items,
        "coverage": {
            k: "complete" if v == "complete" else "unknown"
            for k, v in snap["coverage"].items()
            if k in SOURCES
        },
        "source": "snapshot",
        "timestamp": snap.get("timestamp") if isinstance(snap.get("timestamp"), str) else None,
    }
