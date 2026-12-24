"""Exercise the pre-migration Web contract using the same project and source in both modes."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from archscope.web import create_app

PROJECT = {"id": "orders", "repositories": [{"id": "web", "path": "site"}]}
API = "/p/orders/api/"
PROVIDERS = {"company": "bedrock", "personal": "codex"}


def browser(root: Path, mode: str) -> TestClient:
    app = create_app(
        root, None, root / "history.sqlite", 8765, root, deployment=mode, launcher=True
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    session = re.search('name="session" content="(.*?)"', client.get("/").text)
    assert session
    client.headers["X-Archscope"] = session[1]
    return client


def analyze(client: TestClient) -> tuple[int, str]:
    run = client.post(API + "runs", json={"mode": "offline"}).json()["id"]
    nodes = client.get(f"{API}runs/{run}").json()["nodes"]
    (node,) = nodes
    assert nodes[node]["type"] == "AWS::S3::Bucket"
    assert "annotation" not in nodes[node]
    return run, node


@pytest.mark.parametrize("deleted,kept", [("company", "personal"), ("personal", "company")])
def test_replacing_same_named_project_is_isolated_by_mode(tmp_path, monkeypatch, deleted, kept):
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", lambda *a, **kw: pytest.fail("unexpected AWS access"))
    site = tmp_path / "site"
    site.mkdir()
    (site / "demo.yaml").write_text("Resources:\n  Orders:\n    Type: AWS::S3::Bucket\n")

    runs = {}
    pins = {}
    for x, (mode, provider) in enumerate(PROVIDERS.items(), start=1):
        with browser(tmp_path, mode) as client:
            # Legacy clients omitted AWS settings, create_only and preference revisions.
            client.post("/api/projects", json=PROJECT).raise_for_status()
            client.put(API + "preferences", json={"provider": provider}).raise_for_status()
            run, node = analyze(client)
            runs[mode] = run
            annotation = {"node": node, "label": mode, "note": ""}
            client.put(f"{API}runs/{run}/annotation", json=annotation).raise_for_status()
            pins[mode] = {node: {"x": x * 100, "y": 50}}
            layout = client.get(API + "edits?mode=0").json()
            layout.update(mode=0, repository="", instances=False)
            layout["edit"] = {"pins": pins[mode], "hidden": [], "muted": [], "added": []}
            client.put(API + "edits", json=layout).raise_for_status()

    for mode, other in ((deleted, kept), (kept, deleted)):
        with browser(tmp_path, mode) as client:
            assert client.get(f"{API}runs/{runs[other]}").status_code == 404
            assert [r["id"] for r in client.get(API + "runs").json()["runs"]] == [runs[mode]]
            nodes = client.get(f"{API}runs/{runs[mode]}").json()["nodes"]
            (node,) = nodes.values()
            assert node["annotation"]["label"] == mode
            assert client.get(API + "edits?mode=0").json()["edit"]["pins"] == pins[mode]
            bad = client.put(API + "preferences", json={"provider": PROVIDERS[other]})
            assert bad.status_code == 422
            assert client.get(API + "defaults").json()["saved"]["provider"] == PROVIDERS[mode]
            if mode == deleted:
                project = client.get("/api/projects").json()["projects"][0]
                client.delete(
                    "/api/projects/orders", params={"revision": project["revision"]}
                ).raise_for_status()
                client.post("/api/projects", json=PROJECT).raise_for_status()

    with browser(tmp_path, deleted) as client:
        assert client.get(API + "runs").json()["runs"] == []
        assert client.get(API + "edits?mode=0").json()["edit"] is None
        assert not client.get(API + "defaults").json()["saved"]
        analyze(client)
