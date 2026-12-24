"""Validation and reporting shared by offline snapshots and live AWS comparisons."""

import json
import re
from pathlib import Path

from .aws import read_snapshot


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


def record_coverage(graph: dict, snapshot: dict, prefix: str = "") -> None:
    for kind, state in snapshot["coverage"].items():
        if state != "complete":
            graph["diagnostics"].append(
                {"severity": "warning", "code": "INCOMPLETE", "scope": prefix + kind}
            )
