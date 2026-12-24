import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from .adapters import ANALYSIS_ERRORS, parse
from .assist import prepare
from .aws import ERRORS, collect, compare
from .bedrock import enrich, options
from .discover import discover
from .providers import NAMES, available, environment, record, select
from .report import report


def analyze_project(
    base: Path, config: Path | None, *, preview: bool = False, cfn_inputs=None
) -> dict:
    settings = yaml.safe_load(config.read_text(encoding="utf-8-sig")) if config else discover(base)
    if cfn_inputs and isinstance(settings, dict):
        settings["cfn_inputs"] = cfn_inputs
    if isinstance(settings, dict) and "repositories" in settings:
        from .workspace import workspace

        return workspace(base, settings, analyze_single, preview)
    from .endpoints import correlate

    result = analyze_single(base, settings, preview=preview)
    correlate(result)
    return result


def analyze_single(base, settings, *, preview=False):
    from .jobs import analyse_cached

    return analyse_cached(
        base, settings, preview, lambda: _analyze_single(base, settings, preview=preview)
    )


def _analyze_single(base, settings, *, preview=False):
    if not isinstance(settings, dict) or set(settings) - {
        "project",
        "environment",
        "roots",
        "repository",
        "cfn_inputs",
    }:
        raise ValueError("configuration")

    def identifier(value):
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,60}", value):
            raise ValueError("identifier")
        return value

    scope = [
        identifier(settings.get(k, default))
        for k, default in (("project", "local"), ("repository", "main"), ("environment", "dev"))
    ]
    roots = []
    inputs = {}
    seen = set()
    paths = set()
    if "roots" not in settings or not isinstance(settings["roots"], list):
        raise ValueError("roots")
    from .pipeline import extract

    ci, edges, warnings = extract(base, scope)
    if not settings["roots"] and not ci:
        raise ValueError("roots")
    for item in settings["roots"]:
        if not isinstance(item, dict) or set(item) - {"region", "parameters", "stack_name"} != {
            "id",
            "kind",
            "path",
        }:
            raise ValueError("root fields")
        key = identifier(item["id"])
        kind = item["kind"]
        if not isinstance(item["path"], str) or Path(item["path"]).drive:
            raise ValueError("path")
        path = (base / item["path"]).resolve()
        if not path.is_relative_to(base) or key in seen or path in paths:
            raise ValueError("duplicate or external input")
        if not ((kind == "cfn" and path.is_file()) or (kind == "terraform" and path.is_dir())):
            raise ValueError("root type")
        seen.add(key)
        paths.add(path)
        roots.append(("R" + "".join(f"{len(s)}_{s}" for s in scope) + "__" + key, kind, path))
        if kind == "cfn":
            uid = roots[-1][0]
            overrides = settings.get("cfn_inputs", {})
            custom = overrides.get(uid, {})
            inputs.update((k, v) for k, v in overrides.items() if k.startswith(uid + "/"))
            if not isinstance(item.get("parameters", {}), dict) or not isinstance(
                item.get("region", ""), str
            ):
                raise ValueError("root configuration")
            inputs[uid] = {
                "stack_name": custom.get("stack_name") or item.get("stack_name"),
                "account_id": custom.get("account_id"),
                "region": custom.get("region", item.get("region")),
                "parameters": {**item.get("parameters", {}), **custom.get("parameters", {})},
            }
    roots.sort()
    try:
        result = (
            parse(base, roots, preview=preview, cfn_inputs=inputs)
            if roots
            else {
                "nodes": {},
                "edges": [],
                "references": {},
                "containers": {},
                "evidence": {},
                "memberships": [],
                "stack_references": [],
                "code_operations": [],
                "diagnostics": [],
                "metadata": {
                    "templates": [],
                    "roots": [],
                    "stack_status": {},
                    "input_formats": {},
                    "partial": False,
                },
                **({"candidates": []} if preview else {}),
            }
        )
    except ANALYSIS_ERRORS:
        # Keep cross-stack resolution intact by retrying all healthy roots together.
        valid = []
        problems = []
        for root in roots:
            try:
                parse(base, [root], cfn_inputs=inputs)
            except ANALYSIS_ERRORS as error:
                problems.append(
                    {
                        "severity": "warning",
                        "code": "ROOT_SKIPPED",
                        "scope": root[0],
                        "reason": type(error).__name__,
                    }
                )
            else:
                valid.append(root)
        if not valid or not problems:
            raise
        result = parse(base, valid, preview=preview, cfn_inputs=inputs)
        result["diagnostics"].extend(problems)
        result["metadata"]["partial"] = True
    result["nodes"].update(ci)
    result["edges"].extend(edges)
    result["diagnostics"].extend(warnings)
    if warnings:
        result["metadata"]["partial"] = True
    result["metadata"]["scope"] = dict(
        zip(("project", "repository", "environment"), scope, strict=True)
    )
    return result


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "benchmark":
        from .benchmark import main as benchmark

        return benchmark(argv[1:])
    parser = argparse.ArgumentParser(
        prog="archscope", epilog="Static evaluation: archscope benchmark --help"
    )
    parser.add_argument("command", choices=["generate"])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path, default=Path("diagram-output"))
    parser.add_argument("--review-relations", action="store_true")
    parser.add_argument("--ai", choices=["off", "assist"], default="off")
    parser.add_argument("--fail-on-warning", action="store_true")
    parser.add_argument("--dot", type=Path)
    parser.add_argument("--aws-account")
    parser.add_argument("--region")
    parser.add_argument("--profile")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--plan-json", type=Path)
    parser.add_argument("--stack", action="append", default=[], help="internalStackId=deployedName")
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--max-api-calls", type=int, default=1000)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--preview", action="store_true")
    checks.add_argument(
        "--check-provider",
        action="store_true",
        help="Verify AI authentication without analysing the repository",
    )
    parser.add_argument("--environment", choices=["company", "personal"])
    parser.add_argument("--provider", choices=NAMES)
    parser.add_argument("--codex-model", default="")
    parser.add_argument("--openai-model", default="")
    parser.add_argument("--ai-timeout", type=int, default=300)
    options(parser)
    args = parser.parse_args(argv)
    try:
        env = environment(args.environment)
    except ValueError:
        print("環境設定を確認してください", file=sys.stderr)
        return 2
    if args.provider and args.provider not in available(env):
        print("この環境では指定されたAIを利用できません", file=sys.stderr)
        return 2
    if args.check_provider:
        try:
            print(select(args, env).probe())
        except (*ERRORS, ValueError, KeyError, TypeError, OSError) as error:
            print("AI接続確認に失敗しました", type(error).__name__, file=sys.stderr)
            return 1
        return 0
    if bool(args.aws_account) != bool(args.region) or (
        (args.profile and not args.aws_account)
        or (args.stack and not args.aws_account)
        or ((args.mapping or args.plan_json) and not (args.aws_account or args.snapshot))
        or (args.snapshot and args.aws_account)
    ):
        return 2
    if args.dot and not args.dot.is_absolute():
        return 2
    try:
        result = analyze_project(
            args.repo.resolve(), args.config, preview=args.preview or args.ai == "assist"
        )
        if args.review_relations and (args.preview or args.ai == "assist"):
            from .assist import with_review

            result = with_review(result, args.repo.resolve())
    except ANALYSIS_ERRORS as exc:
        print("解析失敗:", type(exc).__name__, file=sys.stderr)
        return 1
    except (ValueError, yaml.YAMLError, OSError):
        print("入力設定、パス、IDの重複を確認してください。", file=sys.stderr)
        return 2
    if args.preview:
        print(
            json.dumps(
                {
                    "environment": env,
                    "provider": args.provider or available(env)[0],
                    "requests": prepare(result["candidates"]),
                    "diagnostics": len(result["diagnostics"]),
                },
                indent=2,
            )
        )
        return 0
    if args.ai == "assist":
        try:
            runtime = select(args, env)
        except ValueError as exc:
            print(
                "AIの接続先、リージョン、モデル、単価、予算を確認してください:",
                exc,
                file=sys.stderr,
            )
            return 2
        enrich(result, runtime)
        record(result, runtime)
    if args.aws_account or args.snapshot:
        try:
            mapping = (
                json.loads(args.mapping.read_text(encoding="utf-8-sig")) if args.mapping else {}
            )
            if (
                not isinstance(mapping, dict)
                or set(mapping) - result["nodes"].keys()
                or not all(isinstance(v, str) and v for v in mapping.values())
            ):
                return 2
            from .mapping import plan_hints

            bindings = dict(x.split("=", 1) for x in args.stack)
            hints = (
                plan_hints(json.loads(args.plan_json.read_text(encoding="utf-8-sig")))
                if args.plan_json
                else {}
            )
            if args.snapshot:
                from .aws import read_snapshot

                snap = read_snapshot(args.snapshot)
            else:
                snap = collect(
                    args.aws_account,
                    args.region,
                    args.profile,
                    args.max_api_calls,
                    stacks=bindings.values(),
                )
            result["inventory"] = snap
            result["comparison"] = compare(result["nodes"], snap, mapping, bindings, hints)
            for kind, state in snap["coverage"].items():
                if state != "complete":
                    result["diagnostics"].append(
                        {"severity": "warning", "code": "INCOMPLETE", "scope": kind}
                    )
        except (ValueError, TypeError, OSError, KeyError, AttributeError, *ERRORS) as exc:
            print("AWS照合失敗:", type(exc).__name__, file=sys.stderr)
            return 1
    dest = args.output / "architecture.json"
    try:
        args.output.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            old = json.loads(dest.read_text(encoding="utf-8"))
            if not isinstance(old, dict) or old.get("generator") != "archscope":
                return 2
        result["generator"] = "archscope"
        with TemporaryDirectory(dir=args.output) as tmp:
            file = Path(tmp) / dest.name
            file.write_text(
                json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
            if args.dot:
                html = args.output / "index.html"
                if html.exists() and not html.read_text(encoding="utf8").startswith(
                    "<!doctype html><!-- ArchScope report -->"
                ):
                    return 2
                new = Path(tmp) / "index.html"
                new.write_text(report(result, args.dot), encoding="utf8")
                new.replace(html)
            file.replace(dest)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("出力失敗", file=sys.stderr)
        return 1
    print(f"{len(result['nodes'])} resources, {len(result['edges'])} edges -> {dest}")
    return (
        3
        if args.fail_on_warning and any(d["severity"] == "warning" for d in result["diagnostics"])
        else 0
    )
