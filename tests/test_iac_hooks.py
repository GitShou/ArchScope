"""Detect incompatible parser updates even when an uncommon fallback is not taken."""

import ast
import inspect
from pathlib import Path

import pytest
from template_diagram_generator.expressions import ExpressionEvaluator
from template_diagram_generator.loader import TemplateLoader
from template_diagram_generator.resolver import _Resolver
from template_diagram_generator.terraform import _TerraformResolver

from archscope import iac_resolvers
from archscope.cfn import Loader
from archscope.cfn_expressions import StaticExpressions
from archscope.iac_resolvers import StackResolver, TerraformResolver


@pytest.mark.parametrize(
    "adapter,parent,method",
    [
        (StackResolver, _Resolver, "_index_exports"),
        (StackResolver, _Resolver, "_passed_parameter"),
        (StackResolver, _Resolver, "_parameter_value"),
        (StackResolver, _Resolver, "_target"),
        (StackResolver, _Resolver, "import_value"),
        (TerraformResolver, _TerraformResolver, "_read"),
        (Loader, TemplateLoader, "_load_yaml"),
        (Loader, TemplateLoader, "_load_json"),
        (StaticExpressions, ExpressionEvaluator, "_boolean"),
        (StaticExpressions, ExpressionEvaluator, "_intrinsic"),
    ],
)
def test_resolver_hooks_accept_the_same_arguments(adapter, parent, method):
    # The parent calls these methods and the override may call super().
    def parameters(cls):
        return [
            (p.name, p.kind, p.default)
            for p in inspect.signature(getattr(cls, method)).parameters.values()
        ]

    assert issubclass(adapter, parent)
    assert parameters(adapter) == parameters(parent)


@pytest.mark.parametrize(
    "owner,method,arity",
    [
        (_Resolver, "_record_reference", 6),
        (_Resolver, "_child", 3),
        (_Resolver, "_declaration_state", 4),
        (_TerraformResolver, "_path", 1),
        (ExpressionEvaluator, "_invalid", 2),
    ],
)
def test_pinned_helpers_still_accept_used_call_shape(owner, method, arity):
    inspect.signature(getattr(owner, method)).bind(*([object()] * (arity + 1)))


def test_private_parser_imports_are_confined_to_its_adapters():
    boundary = Path(iac_resolvers.__file__)
    for file in boundary.parent.glob("*.py"):
        if file == boundary:
            continue
        for node in ast.walk(ast.parse(file.read_bytes())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "template_diagram_generator."
            ):
                assert not any(item.name.startswith("_") for item in node.names), file.name
