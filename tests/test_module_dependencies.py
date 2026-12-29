"""Static imports, including imports inside functions, must form an acyclic graph."""

import ast
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest

import archscope


def imports_of(source: str, package: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(item.name for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            parent = resolve_name("." * node.level + (node.module or ""), package)
            found.add(parent)
            # "from . import x" and "from archscope import x" can import submodules.
            if parent == "archscope" or parent.startswith("archscope."):
                found.update(f"{parent}.{item.name}" for item in node.names)
    return found


@pytest.fixture(scope="module")
def dependencies() -> dict[str, set[str]]:
    folder = Path(archscope.__file__).parent
    graph = {}
    for file in sorted(folder.rglob("*.py")):
        package = ".".join(("archscope", *file.parent.relative_to(folder).parts))
        name = package if file.stem == "__init__" else f"{package}.{file.stem}"
        graph[name] = imports_of(file.read_text(encoding="utf-8"), package)
    return graph


def test_imports_include_local_and_aliased_modules():
    source = """
def parse():
    import archscope.endpoints as ep
    from . import tf_dependencies as tf
    from .server_operations import factory
    from archscope import assist
"""
    assert {
        "archscope.endpoints",
        "archscope.tf_dependencies",
        "archscope.server_operations",
        "archscope.assist",
    } <= imports_of(source, "archscope")


def test_package_has_no_import_cycles(dependencies):
    # prepare() raises CycleError with the path, even for a function-local back edge.
    TopologicalSorter(
        {module: imports & dependencies.keys() for module, imports in dependencies.items()}
    ).prepare()


def test_offline_dependencies_have_no_path_to_web_or_jobs(dependencies):
    roots = {
        "analysis",
        "cfn",
        "endpoints",
        "iac_cache",
        "local_imports",
        "tf_dependencies",
        "analysis_cache",
    }
    pending: list[tuple[str, ...]] = [(f"archscope.{name}",) for name in roots]
    seen: set[str] = set()
    while pending:
        path = pending.pop()
        module = path[-1]
        if module in seen:
            continue
        seen.add(module)
        assert module.split(".")[0] not in {"fastapi", "starlette", "uvicorn"}, path
        assert module not in {"archscope.web", "archscope.jobs", "archscope.run_lifecycle"}, path
        pending.extend((*path, dep) for dep in dependencies.get(module, ()))
    assert "archscope.analysis_cache" in seen
