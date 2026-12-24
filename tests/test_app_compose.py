import json

import pytest

from archscope import app_compose
from archscope.analysis import analyze_single
from archscope.app_deployment import analyze


def test_compose_merge_precedence_and_evidence():
    files = {
        "Dockerfile": "FROM node\nCMD node server.js",
        "server.js": "",
        "docker-compose.yml": """x-first: &first
  PORT: 8080
  PASSWORD: PRIVATE
x-second: &second
  PORT: 9000
x-base: &base
  build: .
  ports: ["80:8080"]
services:
  web:
    <<: *base
    environment:
      <<: [*first, *second]
  worker:
    environment:
      PORT: 3000
      <<: *first
    <<: *base
    ports: ["88:3000"]
""",
    }
    result = analyze(files, listeners=[{"file": "server.js", "line": 2, "env": "PORT"}])
    assert not result["errors"] and "PRIVATE" not in json.dumps(result)
    web, worker = result["containers"]
    assert (web["port"], web["published"]) == (8080, 80)
    assert (worker["port"], worker["published"]) == (3000, 88)
    assert {"file": "docker-compose.yml", "line": 7} in web["sites"]


def test_compose_services_are_local_to_their_file(tmp_path):
    (tmp_path / "docker-compose.base.yml").write_text("""services:
  web:
    image: repo/test:latest
    depends_on:
      db: {condition: service_started}
  db: {image: postgres}
""")
    (tmp_path / "docker-compose.logging.yml").write_text("""services:
  web:
    depends_on: [db, log]
  log:
    environment: {USER: PRIVATE}
""")
    graph = analyze_single(tmp_path, {})
    assert "PRIVATE" not in json.dumps(graph) and "repo/test" not in json.dumps(graph)
    nodes = graph["nodes"]
    assert len(nodes) == 4 and all(n["type"] == "CI::Docker::Service" for n in nodes.values())
    assert len(graph["edges"]) == 2
    for edge in graph["edges"]:
        src, dst = nodes[edge["source_id"]], nodes[edge["target_id"]]
        assert src["source"]["template"] == dst["source"]["template"]
        assert edge["kind"] == "COMPOSE_DEPENDS_ON" and edge["status"] == "conditional"
        assert edge["source_lines"] == ([5] if dst["logical_id"] == "db" else [3])
    unit = graph["_applications"][0]
    assert any("依存先" in issue["reason"] for issue in unit["report"]["issues"])
    assert sum("service_hash" in row for row in unit["deploy"]["containers"]) == 2


@pytest.mark.parametrize(
    "bad",
    [
        "services: {app: {image: first, image: second}}",
        "services: {app: {<<: invalid}}",
        "services: {app: &a {<<: *a}}",
        "services: {app: !Unknown {image: x}}",
    ],
)
def test_bad_merge_never_erases_independent_compose_file(tmp_path, bad):
    (tmp_path / "compose.bad.yml").write_text(bad)
    (tmp_path / "compose.valid.yml").write_text("services: {ok: {image: test}}")
    graph = analyze_single(tmp_path, {})
    assert graph["metadata"]["partial"]
    assert [n["logical_id"] for n in graph["nodes"].values()] == ["ok"]
    assert graph["_applications"][0]["deploy"]["errors"] == ["compose.bad.yml"]


def test_expansion_limit_is_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(app_compose, "_MAX_SERVICES", 1)
    (tmp_path / "compose.yml").write_text("services: {db: &base {image: test}, api: *base}")
    graph = analyze_single(tmp_path, {})
    assert graph["metadata"]["partial"] and not graph["nodes"]
    issues = graph["_applications"][0]["report"]["issues"]
    assert issues[0]["file"] == "compose.yml" and "上限" in issues[0]["reason"]


@pytest.mark.parametrize("value", ["false", "{condition: unknown}", "{restart: '1'}"])
def test_invalid_dependency_does_not_hide_valid_siblings(tmp_path, value):
    (tmp_path / "compose.yml").write_text(f"""services:
  api:
    depends_on:
      db: {value}
      queue: {{condition: service_healthy, restart: true}}
  db: {{image: postgres}}
  queue: {{image: rabbitmq}}
  web: {{depends_on: [on]}}
  on: {{image: redis}}
""")
    graph = analyze_single(tmp_path, {})
    assert graph["metadata"]["partial"]
    assert {graph["nodes"][e["target_id"]]["logical_id"] for e in graph["edges"]} == {"queue", "on"}
