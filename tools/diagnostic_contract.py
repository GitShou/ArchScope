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


def literal_codes(tree: ast.Module) -> set[str]:
    codes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            values = [v for k, v in zip(node.keys, node.values) if literal(k) == "code"]
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "dict"
        ):
            values = [k.value for k in node.keywords if k.arg == "code"]
        else:
            continue
        for value in values:
            code = literal(value)
            if code.isidentifier() and code.isupper():
                codes.add(code)
    return codes


def contract() -> dict:
    codes = DYNAMIC.copy()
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
        codes.update(literal_codes(tree))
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
        "mcp": {name: data[1] for name, data in sorted(RULES.items())},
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
