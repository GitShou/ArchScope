"""Read both unversioned and current runs without rewriting the original history."""

import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import batched
from pathlib import Path

from fastapi import HTTPException

SCHEMA_VERSION = 1


def encode(graph: dict) -> str:
    metadata = dict(graph["metadata"], schema_version=SCHEMA_VERSION)
    return json.dumps({**graph, "metadata": metadata}, separators=(",", ":"))


def fingerprint(item: dict) -> str:
    transient = {"decision", "conflict_resolved", "round", "evidence_id"}
    evidence = {key: value for key, value in item.items() if key not in transient}
    return hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()


def _validate(graph: dict) -> None:
    nodes = graph["nodes"]
    if not isinstance(nodes, dict) or not all(
        isinstance(node, dict) and isinstance(node.get("type"), str) for node in nodes.values()
    ):
        raise TypeError("nodes")
    for key, fields in (
        ("edges", ("source_id", "target_id", "kind", "status")),
        ("code_operations", ("from", "to", "operation", "kind")),
        ("diagnostics", ()),
        ("inferred", ()),
    ):
        rows = graph.get(key, [])
        if not isinstance(rows, list) or any(
            not isinstance(row, dict)
            or not all(isinstance(row.get(field), str) for field in fields)
            for row in rows
        ):
            raise TypeError(key)
    if any(
        edge.get("operation") is not None and not isinstance(edge["operation"], str)
        for edge in graph.get("edges", [])
    ):
        raise TypeError("edge operation")


def load(db: Path, scope: str, run_id: int, *, details: bool = False) -> dict:
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute(
            "SELECT data,partial FROM runs WHERE scope=? AND id=?", (scope, run_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "指定された履歴がありません")
        try:
            graph = json.loads(row[0])
            # v0 has the same payload and no schema_version.
            metadata = graph.setdefault("metadata", {})
            version = metadata.get("schema_version", 0)
            if type(version) is not int:
                raise TypeError("schema version")
            if version not in (0, SCHEMA_VERSION):
                raise HTTPException(
                    409, "この版では履歴を読み込めません。作成元の版を確認してください"
                )
            _validate(graph)
            # Older investigations could be stored without either partial flag.
            investigation = graph.get("investigation") or {}
            if row[1] or investigation.get("reason") == "cancelled":
                metadata["partial"] = True
            graph.setdefault("edges", [])
            graph.setdefault("code_operations", [])
            graph.setdefault("diagnostics", [])
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            raise HTTPException(422, "保存した解析履歴の形式を確認してください") from exc
        if details:
            _decorate(conn, scope, graph)
        return graph


def _decorate(conn: sqlite3.Connection, scope: str, graph: dict) -> None:
    for node, kind, label, note in conn.execute(
        "SELECT node,kind,label,note FROM annotations WHERE scope=?", (scope,)
    ):
        resource = graph["nodes"].get(node)
        if resource and resource["type"] == kind:
            resource["annotation"] = {"label": label, "note": note}
    items = graph.get("inferred", [])
    digests = [fingerprint(item) for item in items]
    decisions: dict[str, str] = {}
    for chunk in batched(dict.fromkeys(digests), 500):
        placeholders = ",".join("?" for _ in chunk)
        decisions.update(
            conn.execute(
                f"SELECT digest,decision FROM reviews WHERE scope=? AND digest IN ({placeholders})",
                (scope, *chunk),
            )
        )
    for item, digest in zip(items, digests, strict=True):
        item["decision"] = decisions.get(digest, "pending")

    groups: dict[str, list[dict]] = {}
    for item in items:
        if item.get("conflict"):
            groups.setdefault(item["conflict"], []).append(item)
    if not groups:
        return
    resolved = set()
    for rows in groups.values():
        done = (
            all(row["decision"] != "pending" for row in rows)
            and sum(row["decision"] == "approved" for row in rows) <= 1
        )
        for row in rows:
            row["conflict_resolved"] = done
            if done:
                resolved.add(row["evidence_id"])
    if report := graph.get("investigation"):
        report["conflicts"] = sum(not rows[0]["conflict_resolved"] for rows in groups.values())
        report["unresolved"] = [i for i in report["unresolved"] if i["id"] not in resolved]
        for step in report["plan"]:
            if step["id"] in resolved:
                step.pop("reason", None)
