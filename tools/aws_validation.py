"""Opt-in read-only AWS validation. The report excludes identifiers, paths, values and SDK messages."""

import argparse
import json
from collections import Counter
from pathlib import Path

from archscope.aws import collect, compare
from archscope.catalog import SOURCES
from archscope.cli import analyze_project


def measure(snapshot, nodes):
    rows = compare(nodes, snapshot, {})
    return {
        "types": len(SOURCES),
        "complete": sum(snapshot["coverage"].get(k) == "complete" for k in SOURCES),
        "unverified": [k for k in SOURCES if snapshot["coverage"].get(k) != "complete"],
        "failures": dict(Counter(f["reason"] for f in snapshot["failures"])),
        "calls": snapshot["calls"],
        "matches": dict(Counter(r["status"] for r in rows)),
        "by_name": sum(r["via"] == "name" and r["status"] in {"changed", "present"} for r in rows),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile", required=True)
    p.add_argument("--account", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--limit", required=True, type=int)
    p.add_argument("--iac", type=Path, required=True)
    args = p.parse_args()
    try:
        nodes = analyze_project(args.iac.resolve(strict=True), None)["nodes"]
        if not nodes or not args.profile.strip():
            p.error("Specify an explicit profile and a nonempty IaC fixture.")
        snapshot = collect(args.account, args.region, args.profile, args.limit)
        print(json.dumps(measure(snapshot, nodes)))
    except Exception as exc:  # noqa: BLE001 - CLI must suppress all SDK details
        raise SystemExit(f"Validation failed ({type(exc).__name__}).") from None


if __name__ == "__main__":
    main()
