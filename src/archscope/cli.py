import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from .adapters import ANALYSIS_ERRORS
from .analysis import analyze_project
from .assist import prepare
from .aws import ERRORS, account_mismatch, collect, compare
from .bedrock import enrich, options
from .connections import (
    ENVIRONMENTS,
    MAX_API_CALLS,
    NAMES,
    environment,
    provider_name,
    standard_bedrock_endpoint,
    valid_profile,
    valid_target,
)
from .providers import record, select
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
    if argv and argv[0] == "html":
        from .html_cli import main as html

        return html(argv[1:])
    # Only old invocations may inherit Bedrock settings from the environment.
    legacy = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    legacy.add_argument("--environment", choices=ENVIRONMENTS)
    policy, argv = legacy.parse_known_args(argv)
    try:
        env = environment(policy.environment)
    except ValueError:
        print("管理側の接続制限と起動設定を確認してください", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(
        prog="archscope",
        epilog="Offline HTML: archscope html --help | Static evaluation: archscope benchmark --help",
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
    parser.add_argument("--profile", help="AWS profile for live inventory (required)")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--plan-json", type=Path)
    parser.add_argument("--stack", action="append", default=[], help="internalStackId=deployedName")
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--max-api-calls", type=int, default=MAX_API_CALLS)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--preview", action="store_true")
    checks.add_argument(
        "--check-provider",
        action="store_true",
        help="Verify AI authentication without analysing the repository",
    )
    parser.add_argument(
        "--provider", choices=NAMES, help="Required for AI use or connection checks"
    )
    parser.add_argument("--codex-model", default="")
    parser.add_argument("--openai-model", default="")
    parser.add_argument("--ai-timeout", type=int, default=300)
    options(parser, env=env)
    args = parser.parse_args(argv)
    try:
        provider = provider_name(args.provider, env)
    except ValueError:
        print("この環境では指定されたAIを利用できません", file=sys.stderr)
        return 2
    runtime = None
    if args.check_provider or (args.ai == "assist" and not args.preview):
        if not provider:
            print("AIの接続先を --provider で指定してください", file=sys.stderr)
            return 2
        try:
            if env == "unified" and provider == "bedrock" and args.bedrock_endpoint == "standard":
                args.bedrock_endpoint = standard_bedrock_endpoint(args.bedrock_region)
            runtime = select(args, env)
        except ValueError:
            print(
                f"{provider} の接続先、プロファイル、リージョン、モデル、単価、予算を確認してください",
                file=sys.stderr,
            )
            return 1 if args.check_provider and env != "unified" else 2
    if args.check_provider:
        try:
            print(runtime.probe())
        except (*ERRORS, ValueError, KeyError, TypeError, OSError) as error:
            print(f"{provider} の接続確認に失敗しました", type(error).__name__, file=sys.stderr)
            return 1
        return 0
    if bool(args.aws_account) != bool(args.region) or (
        (args.profile and not args.aws_account)
        or (args.stack and not args.aws_account)
        or ((args.mapping or args.plan_json) and not (args.aws_account or args.snapshot))
        or (args.snapshot and args.aws_account)
    ):
        print("AWS照合の対象、リージョン、入力の組み合わせを確認してください", file=sys.stderr)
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
                    "provider": provider,
                    "requests": prepare(result["candidates"]),
                    "diagnostics": len(result["diagnostics"]),
                },
                indent=2,
            )
        )
        return 0
    # Validate local files and destinations before any billable request.
    if args.aws_account and (
        not valid_target(args.aws_account, args.region, args.max_api_calls)
        or (env == "unified" and not valid_profile(args.profile))
    ):
        print("AWSのアカウント、リージョン、--profile、API上限を確認してください", file=sys.stderr)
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
    if runtime is not None:
        before = len(result["diagnostics"])
        enrich(result, runtime)
        record(result, runtime)
        for warning in result["diagnostics"][before:]:
            if warning["code"] == provider.upper() + "_SKIPPED":
                print(f"{provider} の推論をスキップしました", warning["scope"], file=sys.stderr)
    aws_failed = False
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
            if env != "unified" or args.snapshot:
                print("AWS照合失敗:", type(exc).__name__, file=sys.stderr)
                return 1
            reason = (
                "AWSアカウントが認証先と一致しません"
                if account_mismatch(exc)
                else type(exc).__name__
            )
            scope = f"****{args.aws_account[-4:]}/{args.region} {reason}"
            print("AWS照合失敗", scope, file=sys.stderr)
            result["diagnostics"].append(
                {"severity": "warning", "code": "AWS_TARGET_FAILED", "scope": scope}
            )
            aws_failed = True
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
    if aws_failed:
        return 1
    return (
        3
        if args.fail_on_warning and any(d["severity"] == "warning" for d in result["diagnostics"])
        else 0
    )
