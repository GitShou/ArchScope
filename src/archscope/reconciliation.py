"""Validation and reporting shared by offline snapshots and live AWS comparisons."""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from .aws import account_mismatch, read_snapshot
from .connections import valid_target
from .diagnostic_records import issue_key
from .inventory_details import failure_reason


def resource_names(nodes: dict) -> dict[str, str]:
    return {k: n.get("logical_id", k) for k, n in nodes.items() if not n["type"].startswith("CI::")}


def stack_ids(nodes: dict) -> set[str]:
    return {n["stack_id"] for n in nodes.values() if n.get("stack_id") and not n.get("input_type")}


def validate_bindings(nodes: dict, mapping: dict, bindings: dict) -> None:
    if (
        not isinstance(mapping, dict)
        or set(mapping) - resource_names(nodes).keys()
        or not all(isinstance(v, str) and v.strip() for v in mapping.values())
        or set(bindings) - stack_ids(nodes)
        or not all(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,127}", v) for v in bindings.values())
    ):
        raise ValueError("mapping")


def read_inputs(nodes: dict, mapping: Path | None, snapshot: Path | None, bindings: dict):
    ids = json.loads(mapping.read_text(encoding="utf-8-sig")) if mapping else {}
    validate_bindings(nodes, ids, bindings)
    return ids, read_snapshot(snapshot) if snapshot else None


def failed_target(target: str, scope: str, error: Exception) -> dict:
    return {
        "severity": "warning",
        "code": "AWS_TARGET_FAILED",
        "scope": scope,
        "target": target,
        "reason": "account_mismatch" if account_mismatch(error) else failure_reason(error),
    }


def _coverage_kind(key: str) -> str:
    # Some live coverage keys contain a stack name or a target group ARN.
    # They must not become the scope of a diagnostic or a report.
    if key.startswith("stack:"):
        return "AWS::CloudFormation::Stack"
    if key.startswith("targets:"):
        return "AWS::ElasticLoadBalancingV2::TargetGroup"
    kind = key.removeprefix("relations:")
    return kind if re.fullmatch(r"AWS::[a-zA-Z0-9]+::[a-zA-Z0-9]+", kind) else "AWS"


def _coverage_issues(snapshot: dict):
    reasons: dict[str, set[str]] = defaultdict(set)
    for failure in snapshot.get("failures", []):
        if failure["reason"] in {
            "permission_denied",
            "throttled",
            "api_error",
            "api_limit",
            "connection",
            "invalid_response",
        }:
            reasons[failure["type"]].add(failure["reason"])
    issues = [
        (_coverage_kind(key), state)
        for key, state in snapshot["coverage"].items()
        if state != "complete"
    ]
    # Failures are deduplicated by type/API/reason, not by stack or target group.
    # With several keys of one type we cannot assign any reason to a particular key.
    occurrences = Counter(kind for kind, _ in issues)
    for kind, state in issues:
        if state in {"scope_mismatch", "conflicting_items"}:
            yield kind, state
        elif occurrences[kind] == 1 and len(reasons[kind]) == 1:
            yield kind, next(iter(reasons[kind]))
        else:
            yield kind, "partial" if state == "partial" else "unknown"


def _unconfirmed(nodes: dict, coverage: dict, comparison: list):
    for row in comparison:
        kind = nodes[row["node"]]["type"]
        if not kind.startswith("AWS::"):
            continue
        # A plan group has a placeholder status of "unknown". Only its actual
        # instances count; confirmed and not_found rows need no new diagnosis.
        for i, entry in enumerate(row.get("instances", [row])):
            if entry["status"] != "unknown":
                continue
            # Keep the identity of the design object, never the physical ID.
            subject = row["node"], entry.get("tf_instance_id", i)
            if kind not in coverage:
                yield ("AWS_COVERAGE_MISSING", _coverage_kind(kind), "unknown"), subject
            else:
                reason = (
                    "ambiguous"
                    if entry.get("candidates")
                    else ("unverified" if entry.get("via") else "unmapped")
                )
                yield ("AWS_MATCH_UNKNOWN", _coverage_kind(kind), reason), subject


def record_coverage(
    graph: dict, snapshot: dict, prefix: str = "", *, comparison: list | None = None
) -> None:
    account, region = snapshot.get("account"), snapshot.get("region")
    target = prefix.strip()
    if (
        not target
        and isinstance(account, str)
        and isinstance(region, str)
        and valid_target(account, region)
    ):
        target = f"{account}/{region}"
    counts = Counter(("INCOMPLETE", k, r) for k, r in _coverage_issues(snapshot))
    subjects: dict[tuple, list] = defaultdict(list)
    if comparison:
        for group, subject in _unconfirmed(graph["nodes"], snapshot["coverage"], comparison):
            counts[group] += 1
            subjects[group].append(subject)
    for (code, kind, reason), count in counts.items():
        graph["diagnostics"].append(
            {
                "severity": "info" if code == "AWS_MATCH_UNKNOWN" else "warning",
                "code": code,
                "reason": reason,
                "kind": kind,
                "scope": prefix + kind,
                "count": count,
                **(
                    {"issue_key": issue_key(ids)}
                    if (ids := subjects.get((code, kind, reason)))
                    else {}
                ),
                **({"target": target} if target else {}),
            }
        )
