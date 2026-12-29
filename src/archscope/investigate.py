"""Bounded investigation. Models can select only opaque, precomputed actions."""

import ast
import hashlib
import json
import re
from threading import Event

import boto3
from botocore.config import Config

from .assist import prepare, validate
from .aws import ERRORS
from .investigation_models import InvestigationModels
from .investigation_plan import MAX_AWS, add_inference, finish_plan, make_plan
from .investigation_sources import inspect_related
from .limits import BudgetExceeded
from .python_ops import OPS


class Progress:
    def __init__(self):
        self.cancel = Event()
        self.stage = "待機中"
        self.round = 0

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError

    def snapshot(self, active: bool) -> dict:
        return {
            "active": active,
            "stage": self.stage,
            "round": self.round,
            "cancelled": self.cancel.is_set(),
        }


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
    if row.get("related"):
        return inspect_related(repo, row)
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
    progress.check()
    config = Config(
        retries={"total_max_attempts": 1},
        ignore_configured_endpoint_urls=True,
        connect_timeout=4,
        read_timeout=12,
    )
    session = boto3.Session(region_name=opts.region, profile_name=opts.profile or None)

    def client(name):
        api = session.client(name, region_name=opts.region, config=config)
        if validate := getattr(progress, "check_selection", None):
            validate()
        progress.check()
        return api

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
    report = data["investigation"] = make_plan(data, rows, opts.rounds, opts.focus)
    for key in ("_source_bindings", "_issues", "_omitted"):
        data.pop(key, None)
    proposals = prepare(rows)
    actions = {}
    for i, r in enumerate(rows):
        if not opts.focus or opts.focus in (r["from"], r["to"]):
            actions[f"e{i}"] = ("inspect_source", r)
    snap = data.get("inventory", {})
    aws_targets: set[tuple[str, str]] = set()
    for i, row in enumerate(data.get("comparison", [])):
        kind = data["nodes"][row["node"]]["type"]
        if (
            kind in READS
            and row["status"] in ("present", "changed")
            and (not opts.focus or opts.focus == row["node"])
        ):
            identity = row.get("id")
            if not isinstance(identity, str) or not identity or (kind, identity) in aws_targets:
                continue
            if len(aws_targets) >= MAX_AWS:
                report["omitted"] += 1
                continue
            aws_targets.add((kind, identity))
            actions[f"a{i}"] = (READS[kind][1], (kind, row["id"], row["node"]))
            report["plan"].append(
                {
                    "id": f"a{i}",
                    "action": READS[kind][1],
                    "from": row["node"],
                    "sites": [],
                    "status": "planned",
                }
            )
    log: list[dict] = []
    observations: dict[str, dict] = {}
    report.update(history=log, reason="limit", intent=intent(opts.instruction))
    plan = {step["id"]: step for step in report["plan"]}
    data["inferred"] = []
    usage = data["ai_usage"] = {"api_attempts": 0}

    models = InvestigationModels(runtime)

    def still_current(uid):
        try:
            return inspect_source(repo, actions[uid][1]) == observations[uid]
        except (ValueError, OSError, KeyError, RecursionError, SyntaxError, TypeError, IndexError):
            return False

    def finish(reason):
        # Recheck accumulated observations on every exit, including a stop
        # with no new proposals. Never revive a previously blocked item.
        changed = set()
        for uid in observations:
            if uid.startswith("e") and (plan[uid]["status"] == "blocked" or not still_current(uid)):
                plan[uid].update(status="blocked", reason="source_changed")
                changed.add(uid)
        if changed:
            data["inferred"] = [x for x in data["inferred"] if x["evidence_id"] not in changed]
            if reason in ("complete", "limit"):
                reason = "source_changed"
        if progress.cancel.is_set():
            reason = "cancelled"
        finish_plan(data, reason)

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
            for uid in actions:
                if uid.startswith("a") and uid not in menu and uid not in observations:
                    plan[uid].update(status="blocked", reason="api_limit")
            eligible = [p for p in proposals if p["evidence_ids"][0] in observations]
            if (
                not menu
                and not eligible
                and any(s.get("reason") == "api_limit" for s in plan.values())
            ):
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
                + "\n"
                + json.dumps(payload)
            )
            if len(prompt) > 24000:
                return finish("input_limit")
            reply = models.converse(
                step + 1,
                usage,
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": 1024},
            )
            progress.check()
            decision = json.loads(reply["output"]["message"]["content"][0]["text"])
            if not isinstance(decision, dict) or set(decision) != {"action", "proposals"}:
                raise ValueError
            key = decision["action"]
            if not isinstance(key, str) or (key != "stop" and key not in menu):
                return finish("rejected")
            validated = validate({"proposals": decision["proposals"]}, eligible)
            for j in validated:
                uid = eligible[j]["evidence_ids"][0]
                row = actions[uid][1]
                # Validation can happen several rounds after reading a file.
                # Reject changed evidence, even when the model echoed it verbatim.
                if not still_current(uid):
                    plan[uid].update(status="blocked", reason="source_changed")
                    return finish("source_changed")
                add_inference(
                    data, row, uid, observations[uid], models.model_for(step + 1), step + 1
                )
            if key == "stop":
                return finish("complete")
            method, target = actions[key]
            progress.stage = method
            if method == "inspect_source":
                try:
                    result = inspect_source(repo, target)
                except (ValueError, OSError, KeyError, RecursionError, SyntaxError):
                    plan[key].update(status="blocked", reason="source_changed")
                    return finish("source_changed")
                node = target["from"]
            else:
                kind, identity, node = target
                snap["calls"] += 2
                result = observe(opts, kind, identity, progress)
            observations[key] = result
            plan[key]["status"] = "checked"
            log.append(
                {
                    "round": step + 1,
                    "action": method,
                    "node": node,
                    "result": result,
                    "model": models.model_for(step + 1),
                    "id": key,
                }
            )
        finish("limit")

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
            {
                "severity": "warning",
                "code": "INVESTIGATION_STOPPED",
                # Historical diagnostic identity remains stable across the type split.
                "scope": "ValueError" if isinstance(exc, BudgetExceeded) else type(exc).__name__,
                **({"entity_id": opts.focus} if opts.focus in data["nodes"] else {}),
            }
        )
        return finish("budget" if isinstance(exc, BudgetExceeded) else "error")
