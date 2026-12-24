import json

from archscope.cli import analyze_project


def test_jobs_and_docker(tmp_path):
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)
    (folder / "test.yml").write_text(
        "jobs:\n  build: {steps: [{run: SECRET}]}\n  publish: {needs: [build]}\n"
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM node AS builder\nRUN SECRET\nFROM scratch\nCOPY --from=builder /a /b"
    )
    data = analyze_project(tmp_path, None)
    assert len(data["nodes"]) == 4
    assert {e["kind"] for e in data["edges"]} == {"COPY", "NEEDS"}
    assert "SECRET" not in json.dumps(data)
    assert data["metadata"]["templates"] == []


def test_docker_relationships_keep_distinct_kinds_and_all_lines(tmp_path):
    path = tmp_path / "Dockerfile"
    source = """FROM alpine AS build
FROM build
COPY --from=build /a /a
COPY --from=build /b /b
"""

    def edges(prefix):
        path.write_text(prefix + source)
        rows = analyze_project(tmp_path, None)["edges"]
        assert len(rows) == len({row["id"] for row in rows}) == 2
        return {e["kind"]: (e["id"], e["source_lines"]) for e in rows}

    before = edges("")
    assert before == edges("")
    assert before["FROM"][1] == [2]
    assert before["COPY"][1] == [3, 4]
    shifted = edges("\n")
    assert shifted["FROM"] == (before["FROM"][0], [3])
    assert shifted["COPY"] == (before["COPY"][0], [4, 5])
