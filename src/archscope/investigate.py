"""Bounded investigation. Models can select only opaque, precomputed actions."""

import ast
import hashlib
import json
import re
from decimal import Decimal
from threading import Event

import boto3
from botocore.config import Config

from .assist import prepare, validate
from .aws import ERRORS
from .python_ops import OPS


class Progress:
    def __init__(self):
        self.cancel = Event()
        self.stage = "待機中"
        self.round = 0

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError


def intent(text):
    # Never transmit the instruction itself. Map known intents to a fixed vocabulary.
    terms = {
        "network": "通信|接続|経路|ネットワーク|network|route",
        "storage": "保存|書き込み|DB|S3|Dynamo|ストレージ|storage",
        "code": "コード|関数|呼び出し|ソース|code|SDK",
        "monitoring": "監視|ログ|alarm|log",
        "queue": "キュー|送信|非同期|SQS|SNS",
        "summary": "要約|分類|概要|summary",
    }
    return [k for k, v in terms.items() if re.search(v, text, re.IGNORECASE)] or ["relationships"]


def inspect_source(repo, row):
    file = row["file"]
    if isinstance(repo, dict):
        key, _, file = file.partition("/")
        repo = repo[key]
    path = (repo / file).resolve()
    if row.get("review_edge"):
        from .assist import REVIEW_OPS

        if (
            row["operation"] not in REVIEW_OPS
            or not path.is_relative_to(repo)
            or path.stat().st_size > 2**21
        ):
            raise ValueError
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["source_digest"] or not 1 <= row["line"] <= len(
            raw.splitlines()
        ):
            raise ValueError
        return {"operation": row["operation"], "conditional": True, "source_unchanged": True}
    if (
        not path.is_relative_to(repo)
        or path.suffix not in {".py", ".php", ".js", ".ts"}
        or path.stat().st_size > 1024**2
    ):
        raise ValueError
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != row["source_digest"]:
        raise ValueError
    if path.suffix != ".py":
        from .sdk_hints import inspect_calls

        for op, line, column, shape in inspect_calls(raw, path.suffix, row["handler_symbol"]):
            if (op[1], line, column) == (row["operation"], row["line"], row["column"]):
                return shape
        raise ValueError
    for n in ast.walk(ast.parse(raw)):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.lineno == row["line"]
            and n.col_offset == row["column"]
            and n.func.attr in OPS
            and OPS[n.func.attr][1] == row["operation"]
        ):
            return {
                "operation": row["operation"],
                "explicit_destination": any(k.arg == OPS[n.func.attr][2] for k in n.keywords),
                "arguments": len(n.args) + len(n.keywords),
            }
    raise ValueError


READS = {
    "AWS::EC2::Instance": ("ec2", "describe_instances", "InstanceIds", "Reservations"),
    "AWS::EC2::Subnet": ("ec2", "describe_subnets", "SubnetIds", "Subnets"),
    "AWS::EC2::SecurityGroup": ("ec2", "describe_security_groups", "GroupIds", "SecurityGroups"),
    "AWS::ElasticLoadBalancingV2::TargetGroup": (
        "elbv2",
        "describe_target_health",
        "TargetGroupArn",
        "TargetHealthDescriptions",
    ),
    "AWS::EFS::FileSystem": ("efs", "describe_file_systems", "FileSystemId", "FileSystems"),
    "AWS::RDS::DBCluster": ("rds", "describe_db_clusters", "DBClusterIdentifier", "DBClusters"),
    "AWS::ElasticLoadBalancingV2::LoadBalancer": (
        "elbv2",
        "describe_load_balancers",
        "LoadBalancerArns",
        "LoadBalancers",
    ),
    "AWS::ElastiCache::ReplicationGroup": (
        "elasticache",
        "describe_replication_groups",
        "ReplicationGroupId",
        "ReplicationGroups",
    ),
    "AWS::RDS::DBInstance": ("rds", "describe_db_instances", "DBInstanceIdentifier", "DBInstances"),
    "AWS::DocDB::DBCluster": ("docdb", "describe_db_clusters", "DBClusterIdentifier", "DBClusters"),
    "AWS::DynamoDB::Table": ("dynamodb", "describe_table", "TableName", "Table"),
    "AWS::CloudWatch::Alarm": ("cloudwatch", "describe_alarms", "AlarmNames", "MetricAlarms"),
}


def observe(opts, kind, identity, progress):
    config = Config(
        retries={"total_max_attempts": 1},
        ignore_configured_endpoint_urls=True,
        connect_timeout=4,
        read_timeout=12,
    )
    session = boto3.Session(region_name=opts.region, profile_name=opts.profile or None)

    def client(name):
        return session.client(name, region_name=opts.region, config=config)

    if client("sts").get_caller_identity()["Account"] != opts.account:
        raise ValueError
    progress.check()
    service, method, arg, field = READS[kind]
    response = getattr(client(service), method)(
        **{arg: [identity] if arg.endswith("s") else identity}
    )
    items = response[field]
    if field == "Reservations":
        items = [i for r in items for i in r["Instances"]]
    if isinstance(items, dict):
        items = [items]
    info = {"matches": len(items)}
    if items:
        row = items[0]
        info.update(
            {
                "security_groups": len(row.get("SecurityGroups", row.get("VpcSecurityGroups", []))),
                "multi_az": bool(row.get("MultiAZ")),
                "dimensions": len(row.get("Dimensions", [])),
                "has_subnet": bool(row.get("SubnetId")),
                "indexes": len(row.get("GlobalSecondaryIndexes", [])),
            }
        )
        if field == "FileSystems":
            info["mount_targets"] = int(row.get("NumberOfMountTargets", 0))
        if field == "DBClusters":
            info["members"] = len(row.get("DBClusterMembers", []))
        if field == "LoadBalancers":
            info["zones"] = len(row.get("AvailabilityZones", []))
        if field == "ReplicationGroups":
            info["members"] = len(row.get("MemberClusters", []))
            info["multi_az"] = row.get("MultiAZ") == "enabled"
        if field == "TargetHealthDescriptions":
            info["healthy"] = sum(
                x.get("TargetHealth", {}).get("State") == "healthy" for x in items
            )
    return info


def investigate(data, opts, runtime, repo, progress):
    rows = data.pop("candidates", [])
    proposals = prepare(rows)
    actions = {}
    for i, r in enumerate(rows):
        if not opts.focus or opts.focus in (r["from"], r["to"]):
            actions[f"e{i}"] = ("inspect_source", r)
    snap = data.get("inventory", {})
    for i, row in enumerate(data.get("comparison", [])):
        kind = data["nodes"][row["node"]]["type"]
        if (
            kind in READS
            and row["status"] in ("present", "changed")
            and (not opts.focus or opts.focus == row["node"])
        ):
            actions[f"a{i}"] = (READS[kind][1], (kind, row["id"], row["node"]))
    log = []
    observations = {}
    data["investigation"] = {"history": log, "reason": "limit", "intent": intent(opts.instruction)}
    data["inferred"] = []
    usage = data["ai_usage"] = {
        "api_attempts": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "estimated_usd": "0",
    }
    spent = Decimal(0)

    def finish(reason):
        data["investigation"]["reason"] = reason

    try:
        if not actions:
            return finish("no_targets")
        for step in range(opts.rounds):
            progress.round = step + 1
            progress.stage = "調査計画・評価"
            progress.check()
            menu = {
                k: v[0]
                for k, v in actions.items()
                if k not in observations
                and (k.startswith("e") or snap.get("calls", 0) + 2 <= opts.limit)
            }
            eligible = [p for p in proposals if p["evidence_ids"][0] in observations]
            if not menu and not eligible and not observations:
                return finish("api_limit")
            payload = {
                "intent": intent(opts.instruction),
                "available": menu,
                "observations": observations,
                "eligible": eligible,
                "candidates": [p for p in proposals if p["evidence_ids"][0] in actions],
            }
            prompt = (
                'Plan the next AWS investigation step for the requested intent. Return only JSON {"action":"one available ID or stop","proposals":[]}. Choose one ID at a time, never repeat. Use only exact eligible proposals with supporting evidence. End when sufficient. '
                + json.dumps(payload)
            )
            if len(prompt) > 24000:
                return finish("input_limit")
            if runtime.metered:
                runtime.limit = Decimal(opts.budget_usd) - spent
            runtime.calls = 0
            try:
                reply = runtime.converse(
                    modelId=runtime.model,
                    plan=True,
                    messages=[{"role": "user", "content": [{"text": prompt}]}],
                    inferenceConfig={"maxTokens": 1024},
                )
            finally:
                usage["api_attempts"] += runtime.calls
            for t in ("input", "output"):
                usage[t + "_tokens"] += reply["usage"][t + "Tokens"]
            spent = (
                usage["input_tokens"] * runtime.input_rate
                + usage["output_tokens"] * runtime.output_rate
            ) / 1000000
            usage["estimated_usd"] = str(spent)
            progress.check()
            decision = json.loads(reply["output"]["message"]["content"][0]["text"])
            if not isinstance(decision, dict) or set(decision) != {"action", "proposals"}:
                raise ValueError
            key = decision["action"]
            if key != "stop" and key not in menu:
                return finish("rejected")
            validated = validate({"proposals": decision["proposals"]}, eligible)
            for j in validated:
                inferred = dict(rows[proposals.index(eligible[j])], assessment="inferred")
                if inferred not in data["inferred"]:
                    data["inferred"].append(inferred)
            if key == "stop":
                return finish("complete")
            method, target = actions[key]
            progress.stage = method
            if method == "inspect_source":
                result = inspect_source(repo, target)
                node = target["from"]
            else:
                kind, identity, node = target
                snap["calls"] += 2
                result = observe(opts, kind, identity, progress)
            observations[key] = result
            log.append({"round": step + 1, "action": method, "node": node, "result": result})

    except InterruptedError:
        return finish("cancelled")
    except (
        *ERRORS,
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
        SyntaxError,
        RecursionError,
    ) as exc:
        data["diagnostics"].append(
            {"severity": "warning", "code": "INVESTIGATION_STOPPED", "scope": type(exc).__name__}
        )
        return finish("budget" if str(exc) == "budget" else "error")
