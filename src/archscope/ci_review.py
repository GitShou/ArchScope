"""Static CI review against an explicitly identified prior result. No checkout or network."""

import argparse
import json
import os
import re
import subprocess
from collections import Counter
from hashlib import sha256
from pathlib import Path

from .analysis import analyze_project
from .graph_facts import facts
from .workspace import NoAnalysisTargets


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def snapshot(graph, sha, project):

    resource = {}
    relation = {}
    for key, value in facts(graph).items():
        if key[0] == "resource":
            node = graph["nodes"][key[1]]
            resource[digest(key)] = digest([value, node.get("physical_name")])
        else:
            relation[digest(key)] = digest(value)
    diagnostics = Counter(digest([d.get("code"), d.get("scope")]) for d in graph["diagnostics"])
    return {
        "version": 1,
        "templates": sorted(
            {digest(t) for t in graph["metadata"].get("templates", []) if t != "."}
        ),
        "project": project,
        "sha": sha,
        "partial": bool(graph["metadata"].get("partial")),
        "resources": resource,
        "relations": relation,
        "diagnostics": dict(diagnostics),
    }


def unrecognized(repo: Path, paths: set[str]) -> bool:
    """Previously parsed files still on disk cannot be reported as deleted."""

    def failed(exc):
        raise exc

    for folder, dirs, files in os.walk(repo, onerror=failed):
        root = Path(folder)
        for name in files + dirs:
            if digest((root / name).relative_to(repo).as_posix()) in paths:
                return True
        dirs[:] = [
            d
            for d in dirs
            if d not in {".git", "node_modules", ".venv", ".terraform"}
            and not (root / d).is_symlink()
            and not (root / d).is_junction()
        ]
    return False


def valid_templates(record) -> bool:
    paths = record.get("templates")
    return isinstance(paths, list) and all(
        isinstance(t, str) and re.fullmatch("[a-f0-9]{64}", t) for t in paths
    )


def compatible(old, sha, project) -> bool:
    return (
        isinstance(old, dict)
        and type(old.get("version")) is int
        and old["version"] == 1
        and type(old.get("project")) is int
        and old["project"] == project
        and project > 0
        and old.get("sha") == sha
        and valid_templates(old)
    )


def review_checkout(repo: Path, old, args):
    graph = analyze_project(repo, None)
    graph.pop("_source_bindings", None)
    current = snapshot(graph, args.sha, args.project)
    # A damaged current input taints that snapshot. A damaged baseline
    # suppresses its pairwise diff, without tainting the next baseline.
    if compatible(old, args.base_sha, args.project):
        missing = set(old["templates"]) - set(current["templates"])
        if missing and unrecognized(repo, missing):
            current["partial"] = True
    graph["metadata"]["partial"] = current["partial"]
    return current, difference(old, current, args.base_sha), graph


def difference(old, current, base_sha) -> dict:
    # A missing baseline, incompatible scope or failed analysis must never imply deletion.
    if current["partial"]:
        return {"status": "partial"}
    if old is None:
        return {"status": "missing" if base_sha else "initial"}
    if not compatible(old, base_sha, current["project"]):
        return {"status": "incompatible"}
    if old.get("partial") is not False:
        return {"status": "partial"}
    result: dict = {"status": "compared", "base": base_sha}
    for name in ("resources", "relations", "diagnostics"):
        before = old.get(name)
        after = current[name]
        if not isinstance(before, dict) or any(
            not re.fullmatch("[a-f0-9]{64}", key)
            or not (
                type(val) is int and 0 < val < 2**53
                if name == "diagnostics"
                else isinstance(val, str) and re.fullmatch("[a-f0-9]{64}", val)
            )
            for key, val in before.items()
        ):
            return {"status": "incompatible"}
        if name == "diagnostics":
            result[name] = {
                "added": sum((Counter(after) - Counter(before)).values()),
                "removed": sum((Counter(before) - Counter(after)).values()),
            }
            continue
        result[name] = {
            "added": len(after.keys() - before.keys()),
            "removed": len(before.keys() - after.keys()),
            "changed": sum(after[k] != before[k] for k in before.keys() & after.keys()),
        }
    return result


def commit(value: str):
    if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", value) or not value.strip("0"):
        raise argparse.ArgumentTypeError("Expected a complete nonzero commit SHA.")
    return value


def baseline(path):
    if path and path.is_file() and not path.is_symlink() and path.stat().st_size <= 32 * 1024**2:
        try:
            return json.loads(path.read_bytes())
        except (OSError, ValueError, RecursionError):
            return {}
    return None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sha", required=True, type=commit)
    p.add_argument("--project", required=True, type=int)
    p.add_argument("--repo", required=True, type=Path)
    p.add_argument("--base-sha", type=commit)
    p.add_argument("--baseline", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--fail-on-warning", action="store_true")
    p.add_argument(
        "--html", action="store_true", help="Write a team HTML from the same verified graph."
    )
    args = p.parse_args(argv)
    if args.project <= 0:
        p.error("Expected a positive project ID")
    if args.baseline and not args.base_sha:
        p.error("--baseline requires --base-sha")
    try:
        current, diff, graph = review_checkout(
            args.repo.resolve(strict=True), baseline(args.baseline), args
        )
        summary = {
            "sha": args.sha,
            "project": args.project,
            "partial": current["partial"],
            "resources": len(current["resources"]),
            "relations": len(current["relations"]),
            "diagnostics": sum(current["diagnostics"].values()),
            "review": diff,
        }
        args.output.mkdir(exist_ok=False)
        if args.html:
            from .html_cli import _new_file, _render

            document = _render({"graph": graph, "level": "team", "mode": 0, "depth": 4}, args.repo)
            _new_file(args.output / "index.html", document)
        for name, record in [("baseline", current), ("review", summary)]:
            with (args.output / (name + ".json")).open("x", encoding="utf8") as f:
                json.dump(record, f, sort_keys=True)
        print(json.dumps(summary))
        warning = summary["diagnostics"] or diff["status"] not in ("initial", "compared")
        return 3 if args.fail_on_warning and warning else 0
    except (
        subprocess.SubprocessError,
        ValueError,
        OSError,
        NoAnalysisTargets,
        KeyError,
        RuntimeError,
        TypeError,
    ):
        print("Static review failed. No comparison available.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
