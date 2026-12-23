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
