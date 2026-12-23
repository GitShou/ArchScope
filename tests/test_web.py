import re

from fastapi.testclient import TestClient

from archscope.web import create_app


def test_web(tmp_path):
    def start(repo):
        client = TestClient(
            create_app(repo, None, tmp_path / "db.sqlite", 8765, tmp_path),
            base_url="http://127.0.0.1:8765",
        )
        assert client.post("/api/runs").status_code == 403
        token = re.search('name="session" content="(.*?)"', client.get("/").text)[1]
        client.headers.update({"x-archscope": token})
        return client

    repo = tmp_path / "one"
    repo.mkdir()
    path = repo / "template.yaml"
    path.write_text("Resources:\n  Bucket:\n    Type: AWS::S3::Bucket")
    c = start(repo)
    assert c.post("/api/runs", headers={"origin": "https://example.org"}).status_code == 403
    assert c.get("/api/runs", headers={"host": "untrusted"}).status_code == 403
    assert c.post("/api/runs").json()["id"] == 1
    path.write_text(path.read_text() + "\n  Other:\n    Type: AWS::S3::Bucket")
    assert c.post("/api/runs").json()["id"] == 2
    assert c.get("/api/diff/1/2").json()[0]["status"] == "added"
    assert len(start(repo).get("/api/runs").json()["runs"]) == 2
    assert start(tmp_path).get("/api/runs/1").status_code == 404
    path.write_text("Resources: [bad")
    assert c.post("/api/runs").status_code == 422
    assert len(c.get("/api/runs").json()["runs"]) == 2
