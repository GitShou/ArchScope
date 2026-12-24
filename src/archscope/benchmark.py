"""Reproducible static benchmarks. No repository code, AWS or model calls."""

import argparse
import hashlib
import json
import math
import os
import platform
import re
import sys
import tempfile
import time
import tracemalloc
import urllib.request
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from .adapters import ANALYSIS_ERRORS
from .analysis import analyze_project

MANIFEST = json.loads(Path(__file__).with_name("benchmarks.json").read_text(encoding="utf8"))
VERSION = 3


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(case, cache, offline):
    repo, sha = MANIFEST["repos"][case["repo"]]
    single = "path" in case
    url = (
        f"https://raw.githubusercontent.com/{repo}/{sha}/{case['path']}"
        if single
        else f"https://codeload.github.com/{repo}/zip/{sha}"
    )
    target = cache / (case["sha256"] + ".yaml" if single else sha + ".zip")
    if not target.is_file():
        if offline:
            raise FileNotFoundError
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            part = Path(folder) / "input"
            with urllib.request.urlopen(url, timeout=45) as res, part.open("wb") as out:
                while block := res.read(65536):
                    if out.tell() + len(block) > (
                        2**20 if single else (128 if "php_files" in case else 64) * 2**20
                    ):
                        raise ValueError("download size")
                    out.write(block)
            if digest(part) != case["sha256"]:
                raise ValueError("digest")
            part.replace(target)
    if digest(target) != case["sha256"]:
        raise ValueError("digest")
    return target


def unpack(source, base, prefix, suffix=".tf"):
    total = count = 0
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            name = info.filename.partition("/")[2]
            if not name.startswith(prefix) or not name.endswith(suffix):
                continue
            if not re.fullmatch(r"[a-zA-Z0-9_./-]+", name) or any(
                x in ("", ".", "..") for x in name.split("/")
            ):
                raise ValueError("path")
            path = base / name
            total += info.file_size
            count += 1
            if info.file_size > 4 * 2**20 or total > 64 * 2**20 or count > 5000:
                raise ValueError("size")
            if not path.resolve().is_relative_to(base) or any(
                re.fullmatch(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])", p.split(".")[0], re.IGNORECASE)
                for p in name.split("/")
            ):
                raise ValueError("unsafe path")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(archive.read(info))
    if not count:
        raise ValueError("empty")
    return count


def synthetic(base, size):
    for start in range(0, size, 250):
        resources = {}
        for j in range(start, min(start + 250, size)):
            target = f"Table{j // 2}"
            if j % 2 == 0:
                resources[target] = {"Type": "AWS::DynamoDB::Table"}
            else:
                resources[f"Writer{j}"] = {
                    "Type": "AWS::Lambda::Function",
                    "Properties": {"Environment": {"Variables": {"TABLE": {"Ref": target}}}},
                }
        (base / f"stack{start}.json").write_text(
            json.dumps({"Resources": resources}, indent=2), encoding="utf8"
        )
    return math.ceil(size / 250)


def vpc_checks(graph):
    """Selected block dependencies for the pinned VPC root, not runtime connectivity."""
    ids = {n["logical_id"]: k for k, n in graph["nodes"].items()}
    actual = {
        (e["source_id"], e["target_id"])
        for e in graph["edges"]
        if e["kind"] == "DEPENDENCY" and e["status"] == "conditional"
    }
    cases = []
    for zone, other in (("public", "private"), ("private", "public")):
        for kind in ("aws_subnet", "aws_route_table"):
            source = "aws_route_table_association." + zone
            cases.append((source, kind + "." + zone, True))
            cases.append((source, kind + "." + other, False))
        cases.append(("aws_subnet." + zone, "aws_vpc.this", True))
    for dep in ("aws_route_table.public", "aws_internet_gateway.this"):
        cases.append(("aws_route.public_internet_gateway", dep, True))
    return [
        f"{a}->{b}"
        for a, b, expected in cases
        if a not in ids or b not in ids or ((ids[a], ids[b]) in actual) != expected
    ]


def grade(graph, gold):
    if gold is None:
        return None
    labels = {k: n["logical_id"] for k, n in graph["nodes"].items()}
    actual = {
        (labels[e["source_id"]], labels[e["target_id"]])
        for e in graph["edges"]
        if e["kind"] == "DEPENDENCY"
        and e["source_id"] in labels
        and e["target_id"] in labels
        and e["status"] == "confirmed"
    }
    expected = {tuple(x) for x in gold["edges"]}
    nodes = set(gold["nodes"])
    hits = len(actual & expected)
    return {
        "resource_recall": len(nodes & set(labels.values())) / len(nodes),
        "edge_precision": hits / len(actual) if actual else None,
        "edge_recall": hits / len(expected) if expected else None,
        "missing_nodes": len(nodes - set(labels.values())),
        "extra_nodes": len(set(labels.values()) - nodes),
        "missing_edges": len(expected - actual),
        "extra_edges": len(actual - expected),
    }


def php_graph(source, case):
    from .pipeline import extract

    def files():
        total = 0
        seen = set()
        with zipfile.ZipFile(source) as archive:
            for f in archive.infolist():
                if not f.filename.endswith(".php"):
                    continue
                name = f.filename.partition("/")[2]
                total += f.file_size
                if (
                    not re.fullmatch(r"[a-zA-Z0-9_./-]+", name)
                    or any(s in {"", ".", ".."} for s in name.split("/"))
                    or name in seen
                    or f.file_size > 2**21
                    or total > 192 * 2**20
                    or len(seen) >= 20000
                ):
                    raise ValueError("PHP archive")
                seen.add(name)
                yield name, archive.read(f)
        if len(seen) != case["php_files"]:
            raise ValueError("PHP count")

    nodes, edges, diagnostics = extract(None, ["local", case["id"], "dev"], php_files=files())
    return {
        "nodes": nodes,
        "edges": edges,
        "diagnostics": diagnostics,
        "code_operations": [],
        "metadata": {"partial": bool(diagnostics)},
    }


def probes(graph, case, counts):
    if "php_files" in case:
        locations = {
            (n["source"]["template"], n["type"].split("::")[-1], n["source"].get("line"))
            for n in graph["nodes"].values()
        }
        return (
            [
                f"{path}:{line} {kind}"
                for path, kind, line in case["checks"]
                if (path, kind, line) not in locations
            ]
            + [
                f"unexpected {path}:{line}"
                for path, kind, line in case.get("exclude", [])
                if (path, kind, line) in locations
            ]
            + (["incomplete"] if counts else [])
        )
    if case["id"] == "vpc":
        return vpc_checks(graph)
    if "entry" not in case:
        return []
    required = {
        "AWS::EC2::VPC",
        "AWS::ElasticLoadBalancingV2::LoadBalancer",
        "AWS::EFS::FileSystem",
        "AWS::RDS::DBCluster",
        "AWS::AutoScaling::AutoScalingGroup",
    }
    found = {node["type"] for node in graph["nodes"].values() if node["state"] == "true"}
    errors = sorted(required - found)
    expected = {"SSM": 9} if case["id"] == "moodle" else {"EFS": 1}
    startup = Counter(
        e.get("operation")
        for e in graph["edges"]
        if e["kind"] == "BOOTSTRAP" and e["status"] == "conditional"
    )
    if startup != expected:
        errors.append("startup dependencies")
    if bool(graph["metadata"].get("partial")) != (case["id"] == "moodle"):
        errors.append("partial status")
    if counts["NESTED_UNMAPPED"]:
        errors.append("nested URL")
    if counts["NESTED_DUPLICATE_KEY"] != int(case["id"] == "moodle"):
        errors.append("duplicate keys")
    if len(graph.get("nested_templates", {})) < (10 if case["id"] == "moodle" else 12):
        errors.append("nested templates")
    return errors


def measure(base, cfg, case, repeat, memory):
    durations = []
    peaks = []
    hashes = set()
    for _ in range(repeat):
        if memory:
            tracemalloc.start()
        try:
            start = time.perf_counter()
            graph = php_graph(base, case) if "php_files" in case else analyze_project(base, cfg)
            durations.append(round((time.perf_counter() - start) * 1000, 2))
            if memory:
                peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            if memory:
                tracemalloc.stop()
        facts = [
            sorted((k, n["type"], n.get("state")) for k, n in graph["nodes"].items()),
            sorted(
                (e["source_id"], e["target_id"], e["kind"], e["status"]) for e in graph["edges"]
            ),
            graph["code_operations"],
            sorted(
                (k, n["source"]["line"]) for k, n in graph["nodes"].items() if "php_files" in case
            ),
        ]
        hashes.add(hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest())
    counts = Counter(d["code"] for d in graph["diagnostics"])
    return {
        "status": "partial" if graph["metadata"].get("partial") else "ok",
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "edge_kinds": dict(Counter(e["kind"] for e in graph["edges"])),
        "edge_status": dict(Counter(e["status"] for e in graph["edges"])),
        "reference_status": dict(
            Counter(r["status"] for r in graph.get("references", {}).values())
        ),
        "operations": len(graph["code_operations"]),
        "diagnostics": dict(sorted(counts.items())),
        "diagnostic_count": sum(counts.values()),
        "unresolved": sum(n for k, n in counts.items() if "UNRESOLVED" in k),
        "unsupported": counts["UNSUPPORTED_RESOURCE_TYPE"],
        "score": grade(graph, case.get("gold")),
        "failed_probes": probes(graph, case, counts),
        "nested_templates": len(graph.get("nested_templates", {})),
        "node_states": dict(Counter(n.get("state") for n in graph["nodes"].values())),
        "samples_ms": durations,
        "p95_ms": sorted(durations)[math.ceil(0.95 * repeat) - 1],
        "peak_python_bytes": max(peaks, default=None),
        "stable": len(hashes) == 1,
        "graph_sha256": min(hashes),
        "aws_calls": 0,
        "ai_calls": 0,
        "estimated_usd": 0,
        "render_ms": None,
        "ai_gain": None,
    }


def run_case(case, args):
    row = {
        "id": case["id"],
        "commit": MANIFEST["repos"][case["repo"]][1] if "repo" in case else None,
        "sha256": case.get("sha256"),
    }
    with tempfile.TemporaryDirectory(prefix="archscope-bench-") as tmp:
        base = Path(tmp).resolve()
        cfg = None
        if "repo" not in case:
            row["files"] = synthetic(base, args.size)
        else:
            source = download(case, args.cache, args.offline)
            if "php_files" in case:
                base = source
                row["files"] = case["php_files"]
            elif "path" in case:
                (base / "template.yaml").write_bytes(source.read_bytes())
                row["files"] = 1
            elif "entry" in case:
                row["files"] = unpack(source, base, case["prefix"], ".yaml")
                cfg = base / "roots.yaml"
                cfg.write_text(
                    json.dumps(
                        {
                            "roots": [
                                {
                                    "kind": "cfn",
                                    "id": case["id"],
                                    "path": case["prefix"] + case["entry"],
                                    "region": case["region"],
                                    "stack_name": case["id"],
                                }
                            ]
                        }
                    ),
                    encoding="utf8",
                )
            else:
                row["files"] = unpack(source, base, case["prefix"])
                if case["id"] == "vpc":
                    cfg = base / "roots.yaml"
                    cfg.write_text("roots: [{id: vpc, kind: terraform, path: .}]", encoding="utf8")
        row.update(measure(base, cfg, case, args.repeat, args.memory))
    return row


def compare(before, after):
    if before["conditions"] != after["conditions"] or before["version"] != after["version"]:
        raise ValueError("incompatible")

    def index(report):
        return {r["id"]: r for r in report["cases"]}

    a, b = index(before), index(after)
    if not a or a.keys() != b.keys():
        raise ValueError("cases")
    rows = []
    for key, row in b.items():
        old = a[key]
        if any(old.get(k) != row.get(k) for k in ("sha256", "commit")):
            raise ValueError("input changed")
        delta = {
            k: round(row[k] - old[k], 3)
            for k in (
                "nodes",
                "edges",
                "operations",
                "diagnostic_count",
                "unresolved",
                "unsupported",
                "p95_ms",
                "peak_python_bytes",
            )
            if row.get(k) is not None and old.get(k) is not None
        }
        regressions = []
        if row["status"] == "error" or row["status"] == "partial" and old["status"] == "ok":
            regressions.append("status")
        if row.get("failed_probes"):
            regressions.append("dependency_probes")
        if not row.get("stable", True):
            regressions.append("unstable")
        if row.get("score") and old.get("score"):
            for field in ("missing_edges", "extra_edges", "missing_nodes", "extra_nodes"):
                if row["score"][field] > old["score"][field]:
                    regressions.append(field)
        rows.append(
            {
                "id": key,
                "delta": delta,
                "changed": row.get("graph_sha256") != old.get("graph_sha256"),
                "regressions": regressions,
            }
        )
    return rows


def main(argv):
    parser = argparse.ArgumentParser(prog="archscope benchmark")
    parser.add_argument("action", choices=["run", "compare"])
    parser.add_argument("--suite", choices=["public", "large"], default="public")
    parser.add_argument("--size", type=int, default=1000)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--memory", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--baseline", default="previous")
    parser.add_argument("--output", type=Path, default=Path("diagram-output/benchmarks"))
    parser.add_argument(
        "--cache", type=Path, default=Path(tempfile.gettempdir()) / "archscope-public"
    )
    args = parser.parse_args(argv)
    if not 1 <= args.repeat <= 50 or not 2 <= args.size <= 10000:
        parser.error("repeat 1..50, size 2..10000")
    folder = args.output / args.suite
    try:
        if args.action == "compare":
            reports = sorted(folder.glob("run-*.json"))
            if not reports or (len(reports) < 2 and args.baseline == "previous"):
                raise ValueError("baseline missing")
            baseline = reports[-2] if args.baseline == "previous" else Path(args.baseline)
            rows = compare(
                json.loads(baseline.read_text(encoding="utf8")),
                json.loads(reports[-1].read_text(encoding="utf8")),
            )
            print(json.dumps(rows, indent=2))
            return 3 if any(row["regressions"] for row in rows) else 0
        cases = MANIFEST["cases"] if args.suite == "public" else [{"id": "synthetic"}]
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        result = {
            "version": VERSION,
            "timestamp": stamp,
            "conditions": {
                "suite": args.suite,
                "size": args.size if args.suite == "large" else None,
                "repeat": args.repeat,
                "memory": args.memory,
                "platform": platform.platform(),
                "python": platform.python_version(),
                "cpus": os.cpu_count(),
                "manifest": hashlib.sha256(
                    json.dumps(MANIFEST, sort_keys=True).encode()
                ).hexdigest(),
            },
            "cases": [],
        }
        for case in cases:
            try:
                row = run_case(case, args)
            except (
                ValueError,
                TypeError,
                OSError,
                KeyError,
                RecursionError,
                zipfile.BadZipFile,
                *ANALYSIS_ERRORS,
            ) as exc:
                row = {"id": case["id"], "status": "error", "reason": type(exc).__name__}
            result["cases"].append(row)
            print(
                row["id"],
                row["status"],
                row.get("nodes"),
                row.get("edges"),
                row.get("diagnostic_count"),
                row.get("p95_ms"),
                row.get("reason", ""),
                flush=True,
            )
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"run-{stamp}.json"
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            pending = Path(tmp) / "report"
            pending.write_text(json.dumps(result, indent=2), encoding="utf8")
            pending.replace(dest)
        print(dest)
        return (
            1
            if any(r["status"] == "error" or r.get("failed_probes") for r in result["cases"])
            else 0
        )
    except (OSError, TypeError, ValueError, KeyError) as error:
        print("No compatible benchmark results", type(error).__name__, file=sys.stderr)
        return 2
