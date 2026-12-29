"""Changing source formatting must never grant another MCP capability."""

import ast
import runpy
from pathlib import Path

import pytest

contract = runpy.run_path(str(Path(__file__).parents[1] / "tools/diagnostic_contract.py"))


@pytest.mark.parametrize(
    "source",
    [
        "renamed = {'code': 'EXAMPLE_NEW_CODE'}",
        'items = [{"code":\n "EXAMPLE_NEW_CODE", "count":1}]',
        "yield dict(code='EXAMPLE_NEW_CODE')",
    ],
)
def test_literal_diagnostic_variants(source):
    assert contract["emitted_codes"](ast.parse(source)) == {("EXAMPLE_NEW_CODE", "")}


def test_dynamic_and_unrelated_values_are_not_vocabulary():
    src = "dict(name='PRIVATE', code=source); {'value': 'UNKNOWN', 'code': 'invalid status'}"
    assert not contract["emitted_codes"](ast.parse(src))


def test_static_severity_comes_from_the_producer():
    src = "dict(code='PROBE', severity='info'); {'code': 'PROBE', 'severity': 'error'}"
    assert contract["emitted_codes"](ast.parse(src)) == {("PROBE", "info"), ("PROBE", "error")}
