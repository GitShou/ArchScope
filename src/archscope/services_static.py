"""Static service relations. These mappings do not enable live API collection."""

import hashlib
import json
import re
from collections import defaultdict

from .properties import Target, properties

STATIC_TYPES = {
    "aws_sfn_state_machine": "AWS::StepFunctions::StateMachine",
    "aws_opensearch_domain": "AWS::OpenSearchService::Domain",
    "aws_elasticsearch_domain": "AWS::OpenSearchService::Domain",
    "aws_opensearchserverless_collection": "AWS::OpenSearchServerless::Collection",
    "aws_ssm_parameter": "AWS::SSM::Parameter",
    "aws_ssm_document": "AWS::SSM::Document",
    "aws_ssm_association": "AWS::SSM::Association",
    "aws_wafv2_web_acl": "AWS::WAFv2::WebACL",
    "aws_wafv2_web_acl_association": "AWS::WAFv2::WebACLAssociation",
    "aws_wafv2_rule_group": "AWS::WAFv2::RuleGroup",
    "aws_wafv2_ip_set": "AWS::WAFv2::IPSet",
    "aws_scheduler_schedule": "AWS::Scheduler::Schedule",
    "aws_scheduler_schedule_group": "AWS::Scheduler::ScheduleGroup",
}
KINDS = frozenset(STATIC_TYPES.values())
WORKFLOW = "AWS::StepFunctions::StateMachine"
ACL = "AWS::WAFv2::WebACL"


def _task_targets(resource, props):
    # Resolve local object definitions, including Terraform's JSON-encoded object form.
    definition = props.get("definition")
    if not isinstance(definition, dict):
        raw = resource.properties.value
        expr = getattr(raw.get("definition"), "value", None) if isinstance(raw, dict) else None
        if not isinstance(expr, str):
            expr = props.get("definitionstring")
        if not isinstance(expr, str) or len(expr) > 1_000_000:
            yield None
            return
        if expr.startswith("\x24{jsonencode(") and expr.endswith(")}"):
            expr = expr[13:-2]
        try:
            definition = json.loads(expr)
        except (ValueError, RecursionError):
            yield None
            return
    pending = [definition]
    while pending:
        scope = pending.pop()
        if not isinstance(scope, dict):
            continue
        states = scope.get("states", scope.get("States"))
        if not isinstance(states, dict):
            continue
        for state in states.values():
            if not isinstance(state, dict):
                continue
            task = {k.lower(): v for k, v in state.items()}
            if task.get("type") in ("Map", "Parallel"):
                branches = task.get("branches")
                pending.extend(branches if isinstance(branches, list) else [])
                pending.extend([task.get("itemprocessor"), task.get("iterator")])
            if task.get("type") != "Task":
                continue
            if "credentials" in task:
                yield None
                continue
            expected = "AWS::Lambda::Function"
            target = task.get("resource")
            if isinstance(target, str) and ":states:::" in target:
                args = task.get("arguments", task.get("parameters"))
                service = target.split(":states:::", 1)[1].split(":")[0]
                expected = {
                    "lambda": "AWS::Lambda::Function",
                    "dynamodb": "AWS::DynamoDB::Table",
                    "states": WORKFLOW,
                }.get(service)
                field = {
                    "lambda": "functionname",
                    "dynamodb": "tablename",
                    "states": "statemachinearn",
                }.get(service)
                target = (
                    next((v for k, v in args.items() if k.lower() == field), None)
                    if isinstance(args, dict)
                    else None
                )
            if resource.input_type and isinstance(target, str):
                match = re.fullmatch(r"\$\{(aws_\w+\.[\w-]+)\.(?:arn|id|name)\}", target)
                if match:
                    target = Target(resource.stack_id + "#" + match[1])
            yield (target.id, expected) if isinstance(target, Target) else None


def enrich_services(graph, result):
    nodes = result["nodes"]
    types = {k: n["type"] for k, n in nodes.items()}
    active = {
        k
        for k, n in nodes.items()
        if n.get("state") not in {"false", "inactive"} and n.get("tf_instances") != []
    }
    relevant = {k for k in active if types[k] in KINDS}
    if not relevant:
        return
    result["diagnostics"][:] = [
        d
        for d in result["diagnostics"]
        if not (d["code"] == "UNSUPPORTED_RESOURCE_TYPE" and types.get(d.get("entity_id")) in KINDS)
    ]
    refs = defaultdict(list)

    def reference_status(ref):
        return result.get("references", {}).get(ref.id, {}).get("status", ref.status)

    for ref in graph.references.values():
        if (
            reference_status(ref) in ("resolved", "conditional")
            and len(ref.resolved_target_ids) == 1
        ):
            to = ref.resolved_target_ids[0]
            if to in active and ref.source_entity in active:
                refs[ref.source_entity].append((ref, to))
    seen = {(e["source_id"], e["target_id"], e["kind"]) for e in result["edges"]}

    def edge(a, b, kind, op, reference=None, uncertain=False):
        k = (a, b, kind)
        if a == b or a not in active or b not in active or k in seen:
            return
        conditional = (
            uncertain
            or (reference and reference_status(reference) != "resolved")
            or any(nodes[x].get("state") != "true" for x in (a, b))
        )
        seen.add(k)
        result["edges"].append(
            {
                "id": "static-" + hashlib.sha256(repr(k).encode()).hexdigest()[:24],
                "source_id": a,
                "target_id": b,
                "kind": kind,
                "operation": op,
                "status": "conditional" if conditional else "confirmed",
                "rule_id": "static." + op,
                "origin": "automatic",
                "evidence_ids": [],
                "reference": reference.id if reference else None,
            }
        )

    scopes = {}
    for a in relevant:
        if types[a] == ACL:
            scopes[a] = properties(graph.resources[a]).get("scope")
    for a in sorted(relevant | {k for k in refs if types[k] == "AWS::CloudFront::Distribution"}):
        t = types[a]
        resource = graph.resources[a]
        attrs = properties(resource)
        targets = refs[a]
        if t == WORKFLOW:
            unresolved = False
            for task in _task_targets(resource, attrs):
                if task is None or task[0] not in active or types[task[0]] != task[1]:
                    unresolved = True
                    continue
                b = task[0]
                ref = next(
                    (
                        r
                        for r, dest in targets
                        if dest == b
                        and any(
                            str(k).lower() in {"definition", "definitionstring"} for k in r.path[3:]
                        )
                    ),
                    None,
                )
                edge(
                    a,
                    b,
                    "DATA_ACCESS" if types[b] == "AWS::DynamoDB::Table" else "INVOKE",
                    "Task",
                    ref,
                    True,
                )
            if unresolved:
                result["diagnostics"].append(
                    {
                        "code": "WORKFLOW_TARGET_UNRESOLVED",
                        "severity": "info",
                        "entity_id": a,
                        "scope": a,
                    }
                )
        if t == "AWS::Scheduler::Schedule":
            # Only show literal scheduling syntax. Never retain a target payload.
            when = attrs.get("scheduleexpression")
            if (
                isinstance(when, str)
                and len(when) <= 128
                and re.fullmatch(
                    r"(?:rate\(\d+ (?:minute|hour|day)s?\)|at\(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\)|cron\([0-9?*#, /LWN-]{1,100}\))",
                    when,
                )
            ):
                nodes[a]["schedule_expression"] = when
            state = attrs.get("state", "ENABLED")
            nodes[a]["schedule_state"] = state if state in ("ENABLED", "DISABLED") else "UNKNOWN"
        if t == "AWS::WAFv2::WebACLAssociation":
            src = [
                (r, b)
                for r, b in targets
                if types[b] == ACL and str(r.path[-1]).lower().replace("_", "") == "webaclarn"
            ]
            dst = [
                (r, b)
                for r, b in targets
                if str(r.path[-1]).lower().replace("_", "") == "resourcearn"
            ]
            if len(src) == len(dst) == 1:
                ref, acl = src[0]
                link, b = dst[0]
                target = types[b]
                valid = target in {
                    "AWS::ApiGateway::Stage",
                    "AWS::AppSync::GraphQLApi",
                    "AWS::Cognito::UserPool",
                    "AWS::AppRunner::Service",
                    "AWS::EC2::VerifiedAccessInstance",
                    "AWS::Amplify::App",
                }
                if target == "AWS::ElasticLoadBalancingV2::LoadBalancer":
                    lb = properties(graph.resources[b])
                    valid = (
                        lb.get("loadbalancertype", lb.get("type", "application")) == "application"
                    )
                if scopes.get(acl) == "REGIONAL" and valid:
                    edge(
                        acl,
                        b,
                        "PROTECTS",
                        "WebACL",
                        link,
                        reference_status(ref) != "resolved" or nodes[a].get("state") != "true",
                    )
        for ref, b in targets:
            path = [x.lower().replace("_", "") for x in ref.path[3:] if isinstance(x, str)]
            if not path:
                continue
            field = path[-1]
            if (
                t == "AWS::CloudFront::Distribution"
                and field == "webaclid"
                and types[b] == ACL
                and scopes.get(b) == "CLOUDFRONT"
            ):
                edge(b, a, "PROTECTS", "WebACL", ref)
            elif (
                path == (["rolearn"] if t == WORKFLOW else ["target", "rolearn"])
                and types[b] == "AWS::IAM::Role"
                and t in (WORKFLOW, "AWS::Scheduler::Schedule")
            ):
                edge(a, b, "ROLE", "ExecutionRole", ref)
            elif t == "AWS::Scheduler::Schedule":
                if field == "groupname" and types[b] == "AWS::Scheduler::ScheduleGroup":
                    edge(b, a, "CONTAINS", "ScheduleGroup", ref)
                elif "deadletterconfig" in path and types[b] == "AWS::SQS::Queue":
                    edge(a, b, "DEAD_LETTER", "DLQ", ref, True)
                elif path == ["target", "arn"] and nodes[a]["schedule_state"] != "DISABLED":
                    edge(a, b, "EVENT", "Schedule", ref, nodes[a]["schedule_state"] != "ENABLED")
            elif t == "AWS::OpenSearchService::Domain" and "vpcoptions" in path:
                edge(a, b, "ASSOCIATION", "VPC", ref)
            elif t == "AWS::SSM::Association" and (
                (path == ["name"] and types[b] == "AWS::SSM::Document")
                or (field in ("instanceid", "values") and types[b] == "AWS::EC2::Instance")
            ):
                edge(a, b, "ASSOCIATION", "SSM", ref)
            elif t.startswith("AWS::WAFv2::") and types[b] in {
                "AWS::WAFv2::RuleGroup",
                "AWS::WAFv2::IPSet",
            }:
                edge(a, b, "ASSOCIATION", "WAF", ref)
    for a in sorted(refs):
        for ref, b in refs[a]:
            if types[b] == "AWS::SSM::Parameter" and str(ref.attribute).lower() == "value":
                edge(a, b, "CONFIG_REFERENCE", "SSM", ref, True)
