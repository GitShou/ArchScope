from pathlib import Path

from archscope.cli import analyze_project


def test_demo_graph():
    base = Path("examples/priority-a").resolve()
    graph = analyze_project(base, base / "project.yaml")
    assert len(graph["nodes"]) == 9
    assert {e["kind"] for e in graph["edges"]} == {
        "DEPENDENCY",
        "SERVICE_DNS",
        "SELECTOR",
        "HTTP",
        "DB",
    }
    assert sum(e.get("rule_id") == "terraform.expression" for e in graph["edges"]) >= 3
