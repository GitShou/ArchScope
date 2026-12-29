"""Join unresolved references to their diagnostics for the UI, AI plan and MCP."""

import hashlib
import json
from collections import defaultdict


def issue_key(items) -> str:
    """Stable across reordering. Never use line numbers, secrets or presentation labels."""
    parts = sorted(json.dumps(item, sort_keys=True, separators=(",", ":")) for item in items)
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _site(row: dict):
    source = row.get("source")
    if isinstance(source, dict):
        line, column = source.get("line"), source.get("column")
        if all(v is None or type(v) is int for v in (line, column)):
            return line, column
    return None, None


def _matches(row: dict):
    return any(
        token in row["code"]
        for token in ("REFERENCE", "IMPORT_", "PARAMETER_MISSING", "UNRESOLVED_CONDITION")
    )


def diagnostic_records(graph: dict) -> list[dict]:
    """Preserve separate occurrences. Add only references missing from the parser's rows."""
    rows = list(graph.get("diagnostics", ()))
    refs = graph.get("references")
    if not isinstance(refs, dict) or not refs:
        return rows
    paths: dict[tuple, list[int]] = defaultdict(list)
    sites: dict[tuple, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        owner = row.get("entity_id") or row.get("scope")
        if not owner or not _matches(row):
            continue
        key = owner, row.get("path")
        paths[key].append(index)
        sites[key, _site(row)].append(index)
    attached: dict[int, list[str]] = defaultdict(list)
    positions: dict[int, int] = defaultdict(int)
    for uid, ref in refs.items():
        if not isinstance(ref, dict) or ref.get("status") not in (
            "unknown",
            "unresolved",
            "ambiguous",
        ):
            continue
        owner, path = ref.get("source_entity"), ref.get("path")
        if not isinstance(owner, str) or not isinstance(path, str):
            continue
        key = owner, path
        exact = sites.get((key, _site(ref)))
        # Old snapshots may have no location on one side. Never match a
        # different known location just because both paths were redacted.
        if not exact:
            if _site(ref) == (None, None):
                exact = paths.get(key)
            else:
                exact = sites.get((key, (None, None)))
        if exact:
            # JSON sources can lack coordinates and have identical redacted
            # paths. Consume the parser rows in order before reusing a site.
            first = exact[0]
            index = exact[min(positions[first], len(exact) - 1)]
            positions[first] += 1
        else:
            index = len(rows)
            rows.append(
                {
                    "code": "REFERENCE_UNRESOLVED",
                    "entity_id": owner,
                    "path": path,
                    "source": ref.get("source"),
                    "reason": ref["status"],
                }
            )
        attached[index].append(uid)
    for i, ids in attached.items():
        rows[i] = {
            **rows[i],
            "ref_ids": ids,
            "issue_key": issue_key(
                (
                    refs[uid].get("kind"),
                    refs[uid].get("direct_target"),
                    refs[uid].get("direct_target_id"),
                    refs[uid].get("attribute"),
                )
                for uid in ids
            ),
        }
    return rows
