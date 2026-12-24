import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from .adapters import ANALYSIS_ERRORS
from .analysis import analyze_project
from .assist import prepare
from .aws import ERRORS, collect, compare
from .bedrock import enrich, options
from .providers import NAMES, available, environment, record, select
from .reconciliation import read_inputs, record_coverage
from .report import report
from .workspace import NoAnalysisTargets


def output_allowed(directory: Path, html: bool) -> bool:
    dest = directory / "architecture.json"
    if dest.exists():
        old = json.loads(dest.read_text(encoding="utf-8"))
        if not isinstance(old, dict) or old.get("generator") != "archscope":
            return False
    page = directory / "index.html"
    if html and page.exists():
        with page.open(encoding="utf8") as stream:
            return stream.read(64).startswith("<!doctype html><!-- ArchScope report -->")
    return True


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
        result.pop("_source_bindings", None)
        if args.review_relations and (args.preview or args.ai == "assist"):
            from .assist import with_review

            result = with_review(result, args.repo.resolve())
    except NoAnalysisTargets:
        print(
            "解析対象を検出できませんでした。リポジトリとルートを確認してください。",
            file=sys.stderr,
        )
        return 1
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
    # Validate local files and destinations before any billable request.
    if args.aws_account and (
        not re.fullmatch(r"[0-9]{12}", args.aws_account)
        or not re.fullmatch(r"[a-z]{2}(-[a-z]+)+-[0-9]+", args.region)
        or not 1 <= args.max_api_calls <= 1000
    ):
        return 2
    try:
        if args.dot and not args.dot.is_file():
            return 2
        if not output_allowed(args.output, bool(args.dot)):
            return 2
        args.output.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError):
        print("出力先を確認してください。", file=sys.stderr)
        return 1
    if args.aws_account or args.snapshot:
        from .mapping import plan_hints

        try:
            bindings = dict(x.split("=", 1) for x in args.stack)
            mapping, snap = read_inputs(result["nodes"], args.mapping, args.snapshot, bindings)
            hints = (
                plan_hints(json.loads(args.plan_json.read_text(encoding="utf-8-sig")))
                if args.plan_json
                else {}
            )
        except (OSError, TypeError, ValueError, KeyError, AttributeError, RecursionError):
            print("照合設定、対応表、Plan、スナップショットを確認してください。", file=sys.stderr)
            return 2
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
            if snap is None:
                snap = collect(
                    args.aws_account,
                    args.region,
                    args.profile,
                    args.max_api_calls,
                    stacks=bindings.values(),
                )
            result["inventory"] = snap
            result["comparison"] = compare(result["nodes"], snap, mapping, bindings, hints)
            record_coverage(result, snap)
        except (ValueError, TypeError, OSError, KeyError, AttributeError, *ERRORS) as exc:
            print("AWS照合失敗:", type(exc).__name__, file=sys.stderr)
            return 1
    dest = args.output / "architecture.json"
    try:
        if not output_allowed(args.output, bool(args.dot)):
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
