"""Analysis must remain usable with no job runner, FastAPI or shared project state."""

import ast
from importlib.util import resolve_name
from pathlib import Path
from unittest.mock import Mock

import pytest

from archscope import analysis_cache
from archscope.analysis import analyze_project
from archscope.analysis_cache import AnalysisCache, analyse_cached, file_facts


def imports_of(source: Path) -> set[str]:
    # Include function-local imports, absolute imports and "from . import x".
    found = set()
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(item.name for item in node.names)
        if isinstance(node, ast.ImportFrom):
            parent = resolve_name("." * node.level + (node.module or ""), "archscope")
            found.add(parent)
            if parent == "archscope":
                found.update(f"{parent}.{item.name}" for item in node.names)
    return found


def test_offline_dependencies_have_no_path_to_web_or_jobs():
    folder = Path(analysis_cache.__file__).parent
    roots = {
        "analysis",
        "cfn",
        "endpoints",
        "iac_cache",
        "local_imports",
        "tf_dependencies",
        "analysis_cache",
    }
    pending = [(f"archscope.{name}",) for name in roots]
    seen = set()
    while pending:
        path = pending.pop()
        module = path[-1]
        if module in seen:
            continue
        seen.add(module)
        assert module.split(".")[0] not in {"fastapi", "starlette", "uvicorn"}, path
        assert module not in {"archscope.web", "archscope.jobs", "archscope.run_lifecycle"}, path
        if module.startswith("archscope."):
            file = folder / (module.removeprefix("archscope.") + ".py")
            if file.is_file():
                pending.extend((*path, dep) for dep in imports_of(file))
    assert "archscope.analysis_cache" in seen


def test_offline_session_preserves_graph_and_keeps_projects_isolated(tmp_path):
    source = tmp_path / "main.yaml"
    source.write_text("Resources:\n  Bucket: {Type: AWS::S3::Bucket}\n")
    baseline = analyze_project(tmp_path, None)
    assert len(baseline["nodes"]) == 1
    cache = AnalysisCache()
    with cache.activate(lambda: None) as first:
        transient = analyze_project(tmp_path, None)
        assert transient == baseline
        transient["nodes"].clear()
        with AnalysisCache().activate(lambda: None) as other:
            assert analyze_project(tmp_path, None) == baseline
            assert other.counts["reused"] == 0
        assert analyze_project(tmp_path, None) == baseline
        assert first.counts["reused"] == 1 and first.counts["analysed"] == 1
    assert analysis_cache.current.get() is None
    source.write_text("Resources:\n  Queue: {Type: AWS::SQS::Queue}\n")
    with cache.activate(lambda: None) as changed:
        updated = analyze_project(tmp_path, None)
        assert changed.counts["reused"] == 0
    assert updated != baseline and updated == analyze_project(tmp_path, None)


def test_cancellation_does_not_leave_an_active_cache_or_poison_empty_store(tmp_path):
    cache = AnalysisCache()
    check = Mock(side_effect=InterruptedError)
    build = Mock(side_effect=AssertionError("cannot parse after cancellation"))
    with pytest.raises(InterruptedError), cache.activate(check):
        analyse_cached(tmp_path, {}, False, build)
    build.assert_not_called()
    assert analysis_cache.current.get() is None
    assert cache.sizes()["graphs"] == 0
    assert file_facts(("file",), lambda: [1]) == [1]
    assert cache.sizes()["files"] == 0


def test_syntax_limit_and_hit_accounting_are_per_run(monkeypatch):
    monkeypatch.setattr(analysis_cache, "MAX_SYNTAX_BYTES", 4)
    cache = AnalysisCache()
    with cache.activate(lambda: None) as entry:
        entry.remember_syntax(("first",), b"abc")
        entry.remember_syntax(("second",), b"de")
        assert entry.syntax_for(("first",)) is None
        assert entry.syntax_for(("second",)) == b"de"
        assert not entry.counts.get("iac_hits")
    with cache.activate(lambda: None) as next_entry:
        assert next_entry.syntax_for(("second",)) == b"de"
        assert next_entry.syntax_for(("second",)) == b"de"
        assert next_entry.counts["iac_hits"] == 1
    assert cache.sizes()["syntax_bytes"] == 2
    cache.clear()
    assert cache.sizes()["syntax_bytes"] == 0
