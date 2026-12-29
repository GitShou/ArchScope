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


def _valid_diagnostic(row: object) -> bool:
    if not isinstance(row, dict) or not isinstance(row.get("code"), str) or not row["code"].strip():
        return False
    for field in (
        "severity",
        "scope",
        "reason",
        "message",
        "repository",
        "file",
        "entity_id",
        "target",
        "kind",
        "path",
        "title",
        "issue_key",
    ):
        if row.get(field) is not None and not isinstance(row[field], str):
            return False
    if "ref_ids" in row and not _strings(row["ref_ids"]):
        return False
    count = row.get("count", 1)
    if type(count) is not int or not 0 < count < 2**53:
        return False
    return _valid_source(row.get("source"))


def _valid_source(source) -> bool:
    if source is None:
        return True
    return (
        isinstance(source, dict)
        and isinstance(source.get("template"), str)
        and isinstance(source.get("path", ""), str)
        and all(
            source.get(k) is None or type(source[k]) is int and 0 <= source[k] < 2**53
            for k in ("line", "column")
        )
    )


def _strings(items) -> bool:
    return isinstance(items, list) and all(isinstance(x, str) and x for x in items)


def _number(value) -> bool:
    return type(value) is int and 0 <= value < 2**53


def _totals(row) -> bool:
    return (
        isinstance(row, dict)
        and all(_number(row.get(k)) for k in ("roots", "analyzed", "skipped"))
        and row["analyzed"] + row["skipped"] == row["roots"]
    )


def _coverage(row) -> bool:
    if not (
        _totals(row)
        and isinstance(row.get("repository"), str)
        and row["repository"]
        and row.get("mode") in ("auto", "explicit")
        and _number(row.get("excluded_files"))
    ):
        return False
    if "by_kind" not in row:  # Older records may have totals only.
        return True
    by_kind = row["by_kind"]
    kinds = ("cfn", "terraform")
    return (
        isinstance(by_kind, dict)
        and all(_totals(by_kind.get(k)) for k in kinds)
        and all(
            sum(by_kind[k][field] for k in kinds) == row[field]
            for field in ("roots", "analyzed", "skipped")
        )
    )


def _valid_reference(ref) -> bool:
    return (
        isinstance(ref, dict)
        and all(isinstance(ref.get(k), str) for k in ("source_entity", "path", "status"))
        and all(
            ref.get(k) is None or isinstance(ref[k], str)
            for k in ("direct_target", "direct_target_id", "kind", "attribute")
        )
        and _strings(ref.get("resolved_target_ids", []))
        and _valid_source(ref.get("source"))
    )


def _read_coverage(graph: dict) -> None:
    # The summary and the comparison must rely on the same verified scope.
    # A damaged optional record should not make the rest of the diagram unreadable.
    metadata = graph["metadata"]
    damaged = 0
    if "iac_coverage" in metadata:
        rows = metadata["iac_coverage"]
        if not isinstance(rows, list) or not all(_coverage(row) for row in rows):
            del metadata["iac_coverage"]
            damaged += 1
    for field in ("templates", "repositories"):
        if field in metadata and not _strings(metadata[field]):
            del metadata[field]
            damaged += 1
    for field in ("tf_vars_checked", "non_templates"):
        if field in metadata:
            data = metadata[field]
            if not isinstance(data, dict) or not all(_strings(v) for v in data.values()):
                del metadata[field]
                damaged += 1
    if "references" in graph:
        refs = graph["references"]
        if not isinstance(refs, dict):
            graph["references"] = {}
            damaged += 1
        else:
            valid = {k: ref for k, ref in refs.items() if _valid_reference(ref)}
            damaged += len(refs) - len(valid)
            graph["references"] = valid
    if damaged:
        metadata["partial"] = True
        graph["diagnostics"].append(
            {"code": "DIAGNOSTIC_INVALID", "severity": "warning", "count": damaged}
        )


def _read_diagnostics(graph: dict) -> None:
    # A missing collection in an older snapshot is not evidence of a clean analysis.
    if "diagnostics" not in graph:
        graph["metadata"]["diagnostics_recorded"] = False
        graph["diagnostics"] = []
        return
    if type(graph["metadata"].get("diagnostics_recorded", True)) is not bool:
        raise TypeError("diagnostics_recorded")
    rows = graph["diagnostics"]
    if not isinstance(rows, list):
        raise TypeError("diagnostics")
    valid = [row for row in rows if _valid_diagnostic(row)]
    if invalid := len(rows) - len(valid):
        # Keep the rest of the run usable. Never echo the malformed values.
        valid.append({"severity": "warning", "code": "DIAGNOSTIC_INVALID", "count": invalid})
        graph["diagnostics"] = valid


def _validate(graph: dict) -> None:
    nodes = graph["nodes"]
    if not isinstance(nodes, dict) or not all(
        isinstance(node, dict) and isinstance(node.get("type"), str) for node in nodes.values()
    ):
        raise TypeError("nodes")
    for key, fields in (
        ("edges", ("source_id", "target_id", "kind", "status")),
        ("code_operations", ("from", "to", "operation", "kind")),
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
        conn.execute("BEGIN")
        graph = read(conn, scope, run_id)
        if details:
            from .diagnostic_labels import label_diagnostics

            _decorate(conn, scope, graph)
            _application_details(conn, scope, run_id, graph)
            label_diagnostics(graph)
        return graph


def read(conn: sqlite3.Connection, scope: str, run_id: int) -> dict:
    """Read an undecorated graph in the caller's transaction."""
    row = conn.execute(
        "SELECT data,partial FROM runs WHERE scope=? AND id=?", (scope, run_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "指定された履歴がありません")
    return decode(row[0], row[1])


def decode(raw: str, partial: int) -> dict:
    """Use the same compatibility rules for normal reads, comparisons and diagrams."""
    try:
        graph = json.loads(raw)
        # v0 has the same payload and no schema_version.
        metadata = graph.setdefault("metadata", {})
        version = metadata.get("schema_version", 0)
        if type(version) is not int:
            raise TypeError("schema version")
        if version not in (0, SCHEMA_VERSION):
            raise HTTPException(409, "この版では履歴を読み込めません。作成元の版を確認してください")
        _validate(graph)
        # Older investigations could be stored without either partial flag.
        investigation = graph.get("investigation") or {}
        if partial or investigation.get("reason") == "cancelled":
            metadata["partial"] = True
        graph.setdefault("edges", [])
        graph.setdefault("code_operations", [])
        _read_diagnostics(graph)
        _read_coverage(graph)
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise HTTPException(422, "保存した解析履歴の形式を確認してください") from exc
    return graph


def _decorate(conn: sqlite3.Connection, scope: str, graph: dict) -> None:
    for node, kind, label, note in conn.execute(
        "SELECT node,kind,label,note FROM annotations WHERE scope=?", (scope,)
    ):
        resource = graph["nodes"].get(node)
        if resource and resource["type"] == kind:
            resource["annotation"] = {"label": label, "note": note}
    digests = [fingerprint(item) for item in graph.get("inferred", [])]
    decisions: dict[str, str] = {}
    for chunk in batched(dict.fromkeys(digests), 500):
        placeholders = ",".join("?" for _ in chunk)
        decisions.update(
            conn.execute(
                f"SELECT digest,decision FROM reviews WHERE scope=? AND digest IN ({placeholders})",
                (scope, *chunk),
            )
        )
    apply_decisions(graph, decisions, digests)


def apply_decisions(
    graph: dict, decisions: dict[str, str], digests: list[str] | None = None
) -> None:
    """Use the review records already fetched for this snapshot."""
    items = graph.get("inferred", [])
    if digests is None:
        digests = [fingerprint(item) for item in items]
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


def _relations(graph):
    def name(key):
        node = graph["nodes"].get(key, {})
        file = (node.get("source") or {}).get("template", "")
        label = node.get("logical_id", key)
        return f"{file} ({label})" if file else label

    pairs = {
        f"{name(edge['source_id'])} → {name(edge['target_id'])} [{edge['kind']}]"
        for edge in graph.get("edges", ())
        if edge["kind"].startswith("APP_") or edge["kind"] == "SERVICE_DNS"
    }
    pairs.update(
        f"{op['source']['file']} → {name(op['to'])} [{op['operation']}]"
        for op in graph.get("code_operations", ())
    )
    return pairs


def _application_details(conn, scope, run_id, graph):
    report = graph.get("application")
    if not report:
        return
    previous = conn.execute(
        "SELECT id,partial,data FROM runs WHERE scope=? AND id<? ORDER BY id DESC LIMIT 1",
        (scope, run_id),
    ).fetchone()
    if previous:
        try:
            old = decode(previous[2], previous[1])
            before = _relations(old)
            after = _relations(graph)
            if not (
                before
                or after
                or report["flows"]
                or any(r["languages"] for r in report["repositories"])
            ):
                return
            added, removed = sorted(after - before), sorted(before - after)
            report["changes"] = {
                "previous": previous[0],
                "added": added,
                "removed": removed,
                "unchanged": len(before & after),
                "partial": bool(
                    old["metadata"].get("partial")
                    or graph["metadata"].get("partial")
                    or not old.get("application")
                ),
            }
        except (HTTPException, TypeError, ValueError, KeyError, AttributeError, RecursionError):
            # A corrupt or newer previous run must never block the current view.
            pass
    _application_inferences(graph)


def _application_inferences(graph):
    """Attach checked suggestions to their precise call site on read only."""
    from .investigation_sources import APP_TARGETS

    by_site = {}
    for item in graph.get("inferred", ()):
        if (
            item.get("decision") == "rejected"
            or item.get("review_edge")
            or (item.get("conflict") and not item.get("conflict_resolved"))
        ):
            continue
        if item.get("operation") not in APP_TARGETS:
            continue
        by_site.setdefault(
            (
                item.get("from"),
                item.get("file"),
                item.get("line"),
                item.get("reference"),
                item.get("step_index"),
            ),
            set(),
        ).add(item.get("to"))
    if not by_site:
        return
    nodes = graph["nodes"]
    for flow in graph["application"]["flows"]:
        steps = []
        positions = []
        for index, step in enumerate(flow["steps"]):
            if "caller" in step:
                step = {**step, "caller": positions[step["caller"]]}
            positions.append(len(steps))
            steps.append(step)
            file = nodes.get(step["node"], {}).get("source", {}).get("template")
            suggestions = by_site.get((step["node"], file, step["line"], flow["id"], index), set())
            selected = suggestions.intersection(step.get("candidates", ()))
            if len(selected) != 1:
                continue
            key = selected.pop()
            dest = nodes[key]
            repo = dest.get("repository") or graph["metadata"]["scope"].get("repository", "main")
            file = dest["source"]["template"]
            if dest.get("repository"):
                file = file.removeprefix(repo + "/")
            steps.append(
                {
                    "node": key,
                    "kind": "route" if dest["type"] == "CI::Code::Route" else "infrastructure",
                    "label": dest["logical_id"],
                    "status": "inferred",
                    "file": file,
                    "line": dest["source"]["line"],
                    "repository": repo,
                }
            )
        flow["steps"] = steps
