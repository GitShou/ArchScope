"""Export public identifiers, never backend source or actual diagnostic data."""

import argparse
import ast
import json
from pathlib import Path

from archscope.aws_cli import _MESSAGES
from archscope.diagram_diagnostics import RULES, _TF_REASONS

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "frontend/tests/diagnostic-contract.json"
# These codes are formed from a provider name or emitted by the resolver.
DYNAMIC = {
    "BEDROCK_SKIPPED", "OPENAI_SKIPPED", "CODEX_SKIPPED", "INCOMPLETE",
    "AWS_MATCH_UNKNOWN", "AWS_COVERAGE_MISSING", "CFN_DYNAMIC_AMBIGUOUS",
    "CFN_DYNAMIC_UNRESOLVED", "CFN_STARTUP_AMBIGUOUS", "CFN_STARTUP_UNRESOLVED",
}


def literal(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def contract() -> dict:
    codes = DYNAMIC.copy()
    reasons = set(_TF_REASONS) | {"missing_local", "missing_output", "missing_variable", "invalid_iterator"}
    for path in (ROOT / "src/archscope").glob("*.py"):
        if path.stem in {"jobs", "job_journal", "ci_cloud"}:
            continue  # Runtime and CI exit codes have a different audience.
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    code = literal(value)
                    if literal(key) == "code" and code.isidentifier() and code.isupper():
                        codes.add(code)
            if path.stem in {"tf_expressions", "tf_static"} and isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id.lower() == "unknown":
                    if node.args and (reason := literal(node.args[0])):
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
