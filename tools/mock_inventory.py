"""Generate and validate a disposable inventory covering every collector type."""

import json
import tempfile
from collections import Counter
from pathlib import Path

from archscope.aws import compare, read_snapshot
from archscope.catalog import SOURCES


def exercise(size=100):
    nodes = {}
    mapping = {}
    items = []
    for i, (kind, info) in enumerate(sorted(SOURCES.items())):
        for j in range(size):
            key = f"n{i}-{j}"
            value = f"mock-{i}-{j}"
            nodes[key] = {"type": kind, "logical_id": key, "state": "true", "expected": {}}
            mapping[key] = value
            if j % 10 == 0:
                continue
            props = {}
            if info[-1] and j % 10 == 1:
                field = info[-1][0]
                props[field] = "old"
                nodes[key]["expected"][field] = "new"
            items.append({"type": kind, "id": value, "properties": props})
        items.append({"type": kind, "id": f"extra-{i}", "properties": {}})
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "inventory.json"
        p.write_text(json.dumps({"items": items, "coverage": {k: "complete" for k in SOURCES}}))
        snapshot = read_snapshot(p)
        rows = compare(nodes, snapshot, mapping)
        counts = Counter(x["status"] for x in rows)
        if (
            len(snapshot["unmanaged_candidates"]) != len(SOURCES)
            or counts["not_found"] != len(SOURCES) * len(range(0, size, 10))
            or counts["changed"]
            != sum(bool(v[-1]) for v in SOURCES.values()) * len(range(1, size, 10))
        ):
            raise RuntimeError("inventory mismatch")
        snapshot["coverage"] = {}
        unknown = Counter(x["status"] for x in compare(nodes, snapshot, mapping))
        if unknown["unknown"] != counts["not_found"] or unknown["not_found"]:
            raise RuntimeError("incomplete coverage")
        return {
            "types": len(SOURCES),
            "nodes": len(nodes),
            "inventory": len(items),
            "statuses": dict(counts),
            "unmanaged": len(snapshot["unmanaged_candidates"]),
            "incomplete_unknown": unknown["unknown"],
        }


if __name__ == "__main__":
    print(json.dumps(exercise()))
