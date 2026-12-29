"""Export public identifiers, never backend source or actual diagnostic data."""

import argparse
import ast
import json
from pathlib import Path

from archscope.aws_cli import _MESSAGES
from archscope.diagram_diagnostics import _TF_REASONS, RULES

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "frontend/tests/diagnostic-contract.json"
# These codes are formed from a provider name or emitted by the resolver.
DYNAMIC = {
    "BEDROCK_SKIPPED",
    "OPENAI_SKIPPED",
    "CODEX_SKIPPED",
    "INCOMPLETE",
    "AWS_MATCH_UNKNOWN",
    "AWS_COVERAGE_MISSING",
    "CFN_DYNAMIC_AMBIGUOUS",
    "CFN_DYNAMIC_UNRESOLVED",
    "CFN_STARTUP_AMBIGUOUS",
    "CFN_STARTUP_UNRESOLVED",
}


def literal(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def emitted_codes(tree: ast.Module) -> set[tuple[str, str]]:
    emitted: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            row = {literal(k): literal(v) for k, v in zip(node.keys, node.values)}
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "dict"
        ):
            row = {k.arg: literal(k.value) for k in node.keywords if k.arg}
        else:
            continue
        code = row.get("code", "")
        if code.isidentifier() and code.isupper():
            emitted.add((code, row.get("severity", "")))
    return emitted


def contract() -> dict:
    codes = DYNAMIC.copy()
    levels: dict[str, set[str]] = {}
    reasons = set(_TF_REASONS) | {
        "missing_local",
        "missing_output",
        "missing_variable",
        "invalid_iterator",
    }
    for path in (ROOT / "src/archscope").glob("*.py"):
        if path.stem in {"jobs", "job_journal", "ci_cloud"}:
            continue  # Runtime and CI exit codes have a different audience.
        tree = ast.parse(path.read_bytes())
        for code, level in emitted_codes(tree):
            codes.add(code)
            if level in {"info", "warning", "error"}:
                levels.setdefault(code, set()).add(level)
        if path.stem not in {"tf_expressions", "tf_static"}:
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id.lower() == "unknown"
                and node.args
                and (reason := literal(node.args[0]))
            ):
                reasons.add(reason)
    # Never infer MCP permissions from what can be rendered in the UI.
    return {
        "codes": sorted(codes),
        "terraform": sorted(reasons),
        "cli": sorted(_MESSAGES),
        "emitted": {code: sorted(values) for code, values in sorted(levels.items())},
        "mcp": {
            name: {"area": area, "severity": severity, "reason": reason}
            for name, (area, severity, reason) in sorted(RULES.items())
        },
        "mcpTerraform": dict(sorted(_TF_REASONS.items())),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    expected = contract()
    if parser.parse_args().write:
        TARGET.write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    elif json.loads(TARGET.read_bytes()) != expected:
        parser.error("Review changed diagnostics, then run tools/diagnostic_contract.py --write")


if __name__ == "__main__":
    main()
