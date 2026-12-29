"""Run pinned static acceptance cases. Supply a local directory, never fetch or execute inputs."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from archscope.analysis import analyze_single
from archscope.workspace import workspace

DOCS = Path(__file__).resolve().parents[1] / "docs"
CASES = {
    "editor": {"overleaf": "overleaf", "toolkit": "toolkit"},
    "ecommerce": {"ecommerce": "ecommerce"},
    "forms": {"formbricks": "formbricks"},
    "forms-web": {"web": "formbricks/apps/web"},
    "eccube": {"eccube": "eccube"},
    "legacy-orders": {"legacy-orders": "legacy-orders"},
}


def prepare(source, out):
    manifest = json.loads((DOCS / "complex-sources.lock.json").read_bytes())
    if len(manifest) != 5 or sum(len(m["files"]) for m in manifest.values()) != 148:
        raise ValueError("unexpected input manifest")
    for name, meta in manifest.items():
        for rel, expected in meta["files"].items():
            path = source / name / rel
            if not path.resolve().is_relative_to(source) or not path.is_file():
                raise ValueError(f"missing or external input: {name}/{rel}")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"hash mismatch: {name}/{rel}")
            copy = out / name / rel
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(data)
    legacy = DOCS / "fixtures" / "legacy-orders"
    for path in legacy.rglob("*"):
        if path.is_file() and path.resolve().is_relative_to(legacy):
            copy = out / "legacy-orders" / path.relative_to(legacy)
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(path.read_bytes())


def analyze(base, name):
    entries = [{"id": k, "path": v} for k, v in CASES[name].items()]
    return workspace(
        base, {"project": "review-" + name, "repositories": entries}, analyze_single, False
    )


def counts(graph):
    return {
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "flows": len(graph.get("application", {}).get("flows", [])),
        "partial": bool(graph["metadata"].get("partial")),
        "diagnostics": dict(Counter(d["code"] for d in graph["diagnostics"])),
    }


def score(name, graph):
    nodes = graph["nodes"]
    pairs = [(e["kind"], nodes[e["source_id"]], nodes[e["target_id"]]) for e in graph["edges"]]
    edges = Counter((k, a["logical_id"], b["logical_id"]) for k, a, b in pairs)
    types = Counter(n["type"] for n in nodes.values())
    expected = {}
    forbidden = {}
    if name == "ecommerce":
        diagnostics = counts(graph)["diagnostics"]
        expected = {
            "partial": graph["metadata"]["partial"],
            "nested": diagnostics.get("NESTED_PATH") == 6,
            "nested outputs": diagnostics.get("UNRESOLVED_NESTED_OUTPUT") == 16,
            "unsupported": diagnostics.get("UNSUPPORTED_RESOURCE_TYPE") == 63,
            "invalid spec": any(
                d["file"] == "payment-3p/resources/openapi.yaml" and "118行目" in d["reason"]
                for r in graph["application"]["repositories"]
                for d in r["issues"]
            ),
            "api": edges["TRAFFIC", "Api", "GetOrderFunction"],
            "alarm": edges["EVENT", "ApiGateway4XXErrorsAlarm", "AlarmTopic"],
            "reference": edges["DEPENDENCY", "ApiArnParameter", "Api"],
            "metric": edges["ASSOCIATION", "GetOrderP99LatencyAlarm", "GetOrderFunction"],
        }
        forbidden = {
            "reference as traffic": edges["TRAFFIC", "ApiArnParameter", "Api"],
            "metric as traffic": edges["TRAFFIC", "GetOrderP99LatencyAlarm", "GetOrderFunction"],
            "event as traffic": edges["TRAFFIC", "ApiGateway4XXErrorsAlarm", "AlarmTopic"],
        }
    elif name in {"editor", "forms", "forms-web"}:
        if name == "editor":
            expected["mongo"] = edges["COMPOSE_DEPENDS_ON", "sharelatex", "mongo"] == 2
            expected["redis"] = edges["COMPOSE_DEPENDS_ON", "sharelatex", "redis"] == 2
        else:
            expected["pages"] = types["CI::Code::Page"] == 2
            expected["routes"] = types["CI::Code::Route"] == 9
            forbidden["page as API"] = any(
                n["source"]["template"].endswith("page.tsx")
                for n in nodes.values()
                if n["type"] == "CI::Code::Route"
            )
            if name == "forms":
                for svc in ("formbricks", "formbricks-migrate"):
                    expected[svc] = edges["COMPOSE_DEPENDS_ON", svc, "postgres"]
        forbidden["cross-file dependency"] = any(
            a["source"]["template"] != b["source"]["template"]
            for k, a, b in pairs
            if k == "COMPOSE_DEPENDS_ON"
        )
        forbidden["dependency as traffic"] = any(
            k == "TRAFFIC" and a["type"] == "CI::Docker::Service" for k, a, b in pairs
        )
    else:
        storage = [(a["logical_id"], b) for k, a, b in pairs if k == "APP_STORAGE"]
        if name == "eccube":
            for role in ("getOrder", "registerOrder"):
                expected[role] = any(
                    a.endswith("::" + role) and "dtb_order（" in b["logical_id"] for a, b in storage
                )
        else:
            for role in ("oneOrder", "reviseOrder", "close-day.js"):
                expected[role] = any(a.endswith(role) for a, b in storage)
            expected["shared table"] = len({b["id"] for _, b in storage}) == 1
            forbidden["batch as route"] = any(
                "close-day.js" in b["source"]["template"] for k, _, b in pairs if k == "APP_CALL"
            )
        forbidden["in-process traffic"] = any(k == "TRAFFIC" for k, _, _ in pairs)
    return [k for k, v in expected.items() if not v], [k for k, v in forbidden.items() if v]


def signatures(graph: dict) -> dict[str, str]:
    """Hash complete rows (including evidence and multiplicity), never store raw inputs."""
    def fingerprint(value):
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    rows = {
        key: fingerprint(sorted(fingerprint(row) for row in graph.get(key, [])))
        for key in ("edges", "diagnostics", "code_operations")
    }
    for key in ("nodes", "references", "application"):
        rows[key] = fingerprint(graph.get(key))
    rows["partial"] = fingerprint(bool(graph["metadata"].get("partial")))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--compare", type=Path, help="check an independent reference snapshot")
    group.add_argument("--record", type=Path, help="write a NEW reference snapshot")
    args = parser.parse_args()
    expected = json.loads(args.compare.read_bytes()) if args.compare else None
    if args.compare and (not isinstance(expected, dict) or expected.keys() != CASES.keys()):
        parser.error("reference must cover all six cases")
    observed = {}
    failures = 0
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        prepare(args.sources.resolve(), root)
        for name in CASES:
            graph = analyze(root, name)
            again = analyze(root, name)
            missing, wrong = score(name, graph)
            if any(graph[k] != again[k] for k in ("nodes", "edges", "diagnostics", "application")):
                missing.append("repeatability")
            observed[name] = signatures(graph)
            if signatures(again) != observed[name]:
                missing.append("repeated evidence")
            if expected is not None and expected[name] != observed[name]:
                wrong.extend(
                    f"changed {key}" for key in sorted(set(expected[name]) | set(observed[name]))
                    if expected[name].get(key) != observed[name].get(key)
                )
            failures += len(missing) + len(wrong)
            print(name, json.dumps({**counts(graph), "missing": missing, "wrong": wrong}))
    if args.record and not failures:
        with args.record.open("x", encoding="utf-8") as output:
            json.dump(observed, output, sort_keys=True, indent=2)
            output.write("\n")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
