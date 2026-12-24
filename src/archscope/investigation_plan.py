"""Build the local review plan. Never serialize its paths or resource IDs for a model."""

import hashlib
import json
from collections import defaultdict

from .investigation_sources import APP_TARGETS, discover_sources

MAX_SOURCE = 32
MAX_AWS = 32
MAX_ISSUES = 96


def _site(row):
    return row["from"], row["operation"], row["file"], row["line"]


def _call(row):
    key = (*_site(row), row.get("column"))
    return (
        (*key, row["reference"], row.get("step_index")) if row["operation"] in APP_TARGETS else key
    )


def _identity(row):
    return (*_call(row), row["to"], row.get("review_edge"))


def expand_candidates(data: dict, repo, review: bool) -> None:
    """Prioritize SDK calls over optional review of existing conditional edges."""
    existing = data.get("candidates", [])
    limits: list[str] = []
    extra = discover_sources(data, repo, limits=limits)
    for code in limits:
        data["diagnostics"].append({"code": code, "scope": "investigation", "severity": "warning"})
    rows = []
    seen = set()
    suppressed = []
    static = defaultdict(set)
    for op in data.get("code_operations", []):
        site = op["source"]
        static[(op["from"], op["operation"], site["file"], site["operation_line"])].add(op["to"])
    for item in sorted([*existing, *extra], key=lambda r: bool(r.get("review_edge"))):
        if item.get("review_edge") and not review:
            continue
        if any(
            data["nodes"].get(n, {}).get("tf_instances") == []
            or data["nodes"].get(n, {}).get("state") in {"false", "inactive"}
            for n in (item["from"], item["to"])
        ):
            continue
        key = _identity(item)
        if key in seen:
            continue
        seen.add(key)
        known = static.get(_site(item))
        if known:
            if item["to"] not in known:
                suppressed.append(
                    {
                        "code": "static_conflict",
                        "node": item["from"],
                        "to": item["to"],
                        "operation": item["operation"],
                    }
                )
            continue
        rows.append(item)
    data["candidates"] = rows[:MAX_SOURCE]
    data["_issues"] = suppressed[:MAX_ISSUES]
    data["_omitted"] = max(0, len(rows) - MAX_SOURCE) + max(0, len(suppressed) - MAX_ISSUES)


def sites(row: dict) -> list[dict]:
    if row.get("sites"):
        return [
            {k: item[k] for k in ("file", "line", "kind") if k in item} for item in row["sites"]
        ]
    return [{"file": row["file"], "line": row["line"]}]


def _diagnostics(data: dict, focus: str):
    for issue in data.get("_issues", []):
        if not focus or focus in (issue["node"], issue["to"]):
            yield issue
    for d in data.get("diagnostics", []):
        code = d.get("code", "")
        if not any(
            k in code
            for k in (
                "UNRESOLVED",
                "AMBIGUOUS",
                "UNSUPPORTED",
                "MISSING",
                "LIMIT",
                "INCOMPLETE",
                "SKIPPED",
            )
        ):
            continue
        node = d.get("entity_id") or d.get("scope")
        linked = node in data["nodes"] if isinstance(node, str) else False
        if not focus or (linked and focus == node):
            yield {"code": code, **({"node": node} if linked else {})}
    for ref in data.get("references", {}).values():
        node = ref.get("source_entity")
        if ref.get("status") in {"unknown", "unresolved", "ambiguous"} and (
            not focus or focus == node
        ):
            yield {"code": "REFERENCE_UNRESOLVED", "node": node}


def make_plan(data: dict, rows: list, rounds: int, focus: str = "") -> dict:
    plan = []
    issues = []
    omitted = data.get("_omitted", 0)
    for i, row in enumerate(rows):
        if focus and focus not in (row["from"], row["to"]):
            continue
        uid = f"e{i}"
        plan.append(
            {
                "id": uid,
                "action": "inspect_source",
                "from": row["from"],
                "to": row["to"],
                "operation": row["operation"],
                "sites": sites(row),
                "status": "planned",
            }
        )
        issues.append(
            {
                "id": uid,
                "node": row["from"],
                "to": row["to"],
                "operation": row["operation"],
                "code": "pending",
            }
        )
    for issue in _diagnostics(data, focus):
        if len(issues) < MAX_ISSUES:
            issues.append({"id": f"d{len(issues)}", **issue})
        else:
            omitted += 1
    return {"rounds": rounds, "plan": plan, "unresolved": issues, "omitted": omitted}


def add_inference(data: dict, row: dict, uid: str, evidence: dict, model: str, step: int) -> None:
    items = data["inferred"]
    if any(_identity(x) == _identity(row) for x in items):
        return
    # The model cannot supply scores, files or its own supporting evidence.
    # Preserve checksums for future review identity, never raw selectors.
    item = {
        k: row[k]
        for k in (
            "from",
            "to",
            "operation",
            "review_edge",
            "file",
            "line",
            "column",
            "step_index",
            "source_digest",
            "reference",
        )
        if k in row
    }
    proof = sites(row)
    stronger = bool(evidence.get("explicit_destination")) or len(proof) > 1
    item.update(
        assessment="inferred",
        model=model,
        round=step,
        evidence_id=uid,
        evidence_sites=proof,
        confidence="medium" if stronger else "low",
    )
    if row.get("sites"):
        item["evidence_digest"] = hashlib.sha256(
            json.dumps(row["sites"], sort_keys=True).encode()
        ).hexdigest()
    items.append(item)


def finish_plan(data: dict, reason: str) -> None:
    report = data["investigation"]
    report["reason"] = reason
    by_id = {s["id"]: s for s in report["plan"]}
    choices = defaultdict(list)
    for item in data["inferred"]:
        step = by_id[item["evidence_id"]]
        step["status"] = "proposed"
        # Targets are exclusive only for the very same call, not for every
        # use of an operation within a function or on a single source line.
        if not item.get("review_edge"):
            choices[_call(item)].append(item)
    report["conflicts"] = 0
    for key, group in choices.items():
        if len({item["to"] for item in group}) < 2:
            continue
        report["conflicts"] += 1
        members = sorted(
            (item["to"], item.get("evidence_digest", ""), item.get("source_digest", ""))
            for item in group
        )
        conflict = hashlib.sha256(json.dumps([key, members]).encode()).hexdigest()[:24]
        for item in group:
            item.update(conflict=conflict, confidence="low")
            by_id[item["evidence_id"]]["reason"] = "conflict"
    for step in by_id.values():
        if step["status"] == "planned":
            step.update(status="skipped", reason="not_selected" if reason == "complete" else reason)
        elif step["status"] == "checked" and step["action"] == "inspect_source":
            step["reason"] = "no_proposal" if reason == "complete" else reason
    issues = []
    for issue in report["unresolved"]:
        op = by_id.get(issue["id"])
        if op is not None:
            if not op.get("reason"):
                continue
            issue["code"] = op["reason"]
        issues.append(issue)
    for step in by_id.values():
        if step["action"] != "inspect_source" and step.get("reason"):
            issues.append({"id": step["id"], "node": step["from"], "code": step["reason"]})
    report["unresolved"] = issues
