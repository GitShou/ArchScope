import re
import time
from threading import Event

import pytest
from fastapi.testclient import TestClient

from archscope.git_source import sync
from archscope.web import create_app


def ui(tmp_path, config=None):
    app = create_app(tmp_path, config, tmp_path / "history.sqlite", 8765, tmp_path)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers.update(
        {"X-Archscope": re.search('name="session" content="(.*?)"', c.get("/").text)[1]}
    )
    return c


def finish(client, key, base="/api/"):
    for _ in range(150):
        job = client.get(base + "jobs/" + key).json()
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError


def test_unreadable_inputs_explain_the_failure_without_saving_a_run(tmp_path):
    client = ui(tmp_path)
    empty = client.post("/api/preview", json={})
    assert empty.status_code == 422
    assert "リポジトリとルート" in empty.json()["detail"]
    (tmp_path / "NEVER_RETAIN.tf").write_bytes(b"NEVER_RETAIN\xff")
    preview = client.post("/api/preview", json={})
    assert preview.status_code == 422
    reason = preview.json()["detail"]
    assert "文字コード" in reason and "UTF-8" in reason
    assert "NEVER_RETAIN" not in reason
    job = finish(client, client.post("/api/jobs").json()["job"])
    assert job["status"] == "failed" and job["message"] == reason
    assert not client.get("/api/runs").json()["runs"]


@pytest.mark.parametrize("filename", ["app.template", "app", "app.yml"])
def test_explicit_root_invalidation(tmp_path, filename):
    config = tmp_path / "settings.yaml"
    config.write_text(f"roots:\n- {{id: app, kind: cfn, path: {filename}}}\n")
    template = tmp_path / filename
    c = ui(tmp_path, config)

    def run(expected, hits):
        job = finish(c, c.post("/api/jobs").json()["job"])
        assert job["status"] == "completed"
        graph = c.get(f"/api/runs/{job['run']}").json()
        assert [n["logical_id"] for n in graph["nodes"].values()] == [expected]
        assert job["reused"] == hits

    template.write_text("Resources:\n  Before:\n    Type: AWS::S3::Bucket")
    run("Before", 0)
    run("Before", 1)
    template.write_text("Resources:\n  AfterX:\n    Type: AWS::S3::Bucket")
    run("AfterX", 0)
    assert c.get("/api/diff/2/3").json()
    template.unlink()
    assert finish(c, c.post("/api/jobs").json()["job"])["status"] == "failed"
    assert len(c.get("/api/runs").json()["runs"]) == 3


@pytest.mark.parametrize(
    ("filename", "reusable"),
    [("child.yaml", 1), ("child.template", 0), ("child", 0), ("diagram-output/child.yml", 0)],
)
def test_nested_template_must_be_covered_by_fingerprint(tmp_path, filename, reusable):
    (tmp_path / "parent.yaml").write_text(
        "Resources:\n  Child:\n    Type: AWS::CloudFormation::Stack\n"
        f"    Properties:\n      TemplateURL: {filename}\n"
    )
    template = tmp_path / filename
    template.parent.mkdir(exist_ok=True)
    client = ui(tmp_path)

    def run(expected, hits):
        job = finish(client, client.post("/api/jobs").json()["job"])
        assert job["status"] == "completed" and job["reused"] == hits
        nodes = client.get(f"/api/runs/{job['run']}").json()["nodes"].values()
        assert {node["logical_id"] for node in nodes} == {"Child", expected}

    template.write_text("Resources:\n  Before:\n    Type: AWS::S3::Bucket")
    run("Before", 0)
    run("Before", reusable)
    template.write_text("Resources:\n  AfterX:\n    Type: AWS::S3::Bucket")
    run("AfterX", 0)
    assert client.get("/api/diff/2/3").json()


def test_terraform_under_ignored_directory_cannot_reuse_cache(tmp_path):
    from archscope.analysis_cache import fingerprint

    hidden = tmp_path / "diagram-output"
    hidden.mkdir()
    (hidden / "main.tf").write_text('resource "aws_instance" "x" {}')
    roots = [{"id": "explicit", "kind": "terraform", "path": hidden.name}]
    assert fingerprint(tmp_path, {"roots": roots}, False) is None


@pytest.mark.parametrize("broken", [False, True])
def test_missing_or_broken_local_module_is_partial_until_repaired(tmp_path, broken):
    (tmp_path / "main.tf").write_text(
        'resource "aws_s3_bucket" "root" {}\nmodule "m" { source="./.terraform/child" }'
    )
    child = tmp_path / ".terraform/child/main.tf"
    child.parent.mkdir(parents=True)
    if broken:
        child.write_text('resource "aws_instance" "example" {')
    client = ui(tmp_path)

    def run():
        job = finish(client, client.post("/api/jobs").json()["job"])
        assert job["status"] == "completed" and job["reused"] == 0
        return client.get(f"/api/runs/{job['run']}").json()

    for _ in range(2):
        incomplete = run()
        assert incomplete["metadata"].get("partial")
        assert any(d["code"] == "TERRAFORM_MODULE_UNAVAILABLE" for d in incomplete["diagnostics"])
    child.write_text('resource "aws_instance" "example" {}')
    complete = run()
    assert not complete["metadata"].get("partial")
    assert len(complete["nodes"]) == 2


@pytest.mark.parametrize("prefix", ["diagram-output", "ordinary"])
def test_s3_template_fallback_tracks_new_higher_priority_path(tmp_path, prefix):
    config = tmp_path / "settings.yaml"
    config.write_text("roots: [{id: parent, kind: cfn, path: parent.yaml}]")
    (tmp_path / "parent.yaml").write_text(
        "Resources:\n  Child:\n    Type: AWS::CloudFormation::Stack\n"
        f"    Properties:\n      TemplateURL: https://demo.s3.amazonaws.com/{prefix}/child.yaml\n"
    )
    (tmp_path / "child.yaml").write_text("Resources: {Fallback: {Type: 'AWS::S3::Bucket'}}")
    client = ui(tmp_path, config)

    def run(expected):
        job = finish(client, client.post("/api/jobs").json()["job"])
        assert job["status"] == "completed"
        nodes = client.get(f"/api/runs/{job['run']}").json()["nodes"].values()
        assert {node["logical_id"] for node in nodes} == {"Child", expected}
        return job["reused"]

    assert run("Fallback") == 0
    if prefix == "ordinary":
        assert run("Fallback") == 1
    (tmp_path / prefix).mkdir()
    (tmp_path / prefix / "child.yaml").write_text(
        "Resources: {Preferred: {Type: 'AWS::S3::Bucket'}}"
    )
    assert run("Preferred") == 0


def test_projects_and_jobs(tmp_path):
    for key in ("a", "b"):
        (tmp_path / key).mkdir()
        (tmp_path / key / "main.tf").write_text('resource "aws_instance" "web" {}')
    client = ui(tmp_path)
    item = {"id": "sample", "repositories": [{"id": k, "path": k} for k in ("a", "b")]}
    assert client.post("/api/projects", json=item).status_code == 200
    prefix = "/p/sample/api/"
    assert client.get(prefix + "runs", headers={"X-Archscope": "bad"}).status_code == 403

    def run():
        result = client.post(prefix + "jobs")
        assert result.status_code == 202
        job = finish(client, result.json()["job"], prefix)
        assert job["status"] == "completed", job
        return job["reused"]

    assert run() == 0
    assert run() == 2
    (tmp_path / "a/main.tf").write_text('resource "aws_instance" "changed" {}')
    assert run() == 1
    assert client.get(prefix + "runs").json()["runs"][0]["count"] == 2
    assert not client.get("/api/runs").json()["runs"]
    assert (
        client.put(
            prefix + "preferences",
            json={
                "profile": "dev",
                "ai": True,
                "instruction": "SECRET",
                "mapping": {"x": "PRIVATE"},
            },
        ).status_code
        == 200
    )
    assert not client.get("/api/defaults").json()["saved"]
    saved = ui(tmp_path).get(prefix + "defaults").json()["saved"]
    assert saved["profile"] == "dev" and "SECRET" not in str(saved) and "PRIVATE" not in str(saved)
    assert (
        client.post(
            "/api/projects", json={"id": "outside", "repositories": [{"id": "bad", "path": ".."}]}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/projects",
            json={
                "id": "nested",
                "repositories": [{"id": "a", "path": "a"}, {"id": "b", "path": "."}],
            },
        ).status_code
        == 422
    )


@pytest.mark.parametrize("completed", [False, True])
def test_cancel_resume(tmp_path, monkeypatch, completed):
    from archscope import analysis

    (tmp_path / "main.tf").write_text('resource "aws_instance" "web" {}')
    c = ui(tmp_path)
    entered, release = Event(), Event()
    original = analysis.parse

    def pause(*args, **kwargs):
        result = original(*args, **kwargs) if completed else None
        entered.set()
        assert release.wait(5)
        return result if completed else original(*args, **kwargs)

    monkeypatch.setattr(analysis, "parse", pause)
    key = c.post("/api/jobs").json()["job"]
    assert entered.wait(5)
    assert c.post("/api/jobs").status_code == 409
    c.post("/api/cancel")
    release.set()
    assert finish(c, key)["status"] == "cancelled"
    assert not c.get("/api/runs").json()["runs"]
    retry = c.post("/api/jobs/" + key + "/resume").json()["job"]
    # Only a fully parsed repository is eligible for reuse after cancellation.
    assert finish(c, retry)["reused"] == int(completed)
    assert len(c.get("/api/runs").json()["runs"]) == 1


def test_cancel_by_id_never_stops_a_newer_job(tmp_path, monkeypatch):
    from archscope import analysis

    (tmp_path / "main.tf").write_text('resource "aws_instance" "web" {}')
    c = ui(tmp_path)
    first = c.post("/api/jobs").json()["job"]
    assert finish(c, first)["status"] == "completed"
    entered, release = Event(), Event()
    original = analysis.parse

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(analysis, "parse", pause)
    (tmp_path / "main.tf").write_text('resource "aws_instance" "other" {}')
    current = c.post("/api/jobs").json()["job"]
    try:
        assert entered.wait(5)
        assert c.post("/api/jobs/unknown/cancel").status_code == 404
        state = c.post(f"/api/jobs/{first}/cancel").raise_for_status().json()
        assert state["status"] == "completed"
        assert not c.get(f"/api/jobs/{current}").json()["cancelled"]
        assert c.post(f"/api/jobs/{current}/cancel").raise_for_status().json()["cancelled"]
    finally:
        release.set()
    assert finish(c, current)["status"] == "cancelled"
    assert len(c.get("/api/runs").json()["runs"]) == 1


@pytest.mark.parametrize(
    "url,branch,commit",
    [
        ("file:///local", "main", ""),
        ("https://name@github.com/a/b", "main", ""),
        ("https://github.com/a/b", "-x", ""),
        ("https://github.com/a/b", "main", "HEAD~1"),
    ],
)
def test_git_reject(tmp_path, url, branch, commit):
    with pytest.raises(ValueError):
        sync(tmp_path, url, branch, commit)


def test_cached_graph_isolated_and_size_limited(tmp_path, monkeypatch):
    from archscope import analysis_cache

    (tmp_path / "a.yaml").write_text("Resources:\n  Bucket:\n    Type: AWS::S3::Bucket")
    c = ui(tmp_path)

    def run():
        return finish(c, c.post("/api/jobs").json()["job"])

    assert run()["reused"] == 0
    assert run()["reused"] == 1
    assert c.get("/api/runs/1").json() == c.get("/api/runs/2").json()
    monkeypatch.setattr(analysis_cache, "MAX_CACHE_BYTES", 16)
    (tmp_path / "a.yaml").write_text("Resources:\n  Other:\n    Type: AWS::S3::Bucket")
    assert run()["reused"] == 0
    assert run()["reused"] == 0


def test_file_facts(tmp_path):
    (tmp_path / "main.tf").write_text('resource "aws_instance" "web" {}')
    f = tmp_path / "app.py"
    f.write_text("requests.get('https://api.test')")
    c = ui(tmp_path)
    first = finish(c, c.post("/api/jobs").json()["job"])
    assert first["status"] == "completed"
    f.write_text("requests.get('https://other.test')")
    second = finish(c, c.post("/api/jobs").json()["job"])
    assert second["file_hits"] == 1 and second["reused"] == 0


@pytest.mark.parametrize("width", [40, 64])
def test_git_snapshots(tmp_path, monkeypatch, width):
    import subprocess
    import zipfile

    from archscope import git_source

    head = "a" * width
    previous = "b" * width
    calls = []

    def fake_git(root, *args, out=None):
        calls.append(args)
        match args[0]:
            case "clone":
                (root / "mirror.git").mkdir()
            case "fetch":
                assert root.name == "mirror.git"
            case "rev-parse":
                ref = args[-1]
                if ref == "refs/heads/main^{commit}":
                    return head
                if ref == "d" * width + "^{commit}":
                    return previous
                return ref.removesuffix("^{commit}")
            case "merge-base":
                if args[2] != previous:
                    raise subprocess.CalledProcessError(1, args)
                assert args == ("merge-base", "--is-ancestor", previous, head)
            case "archive":
                with zipfile.ZipFile(out, "w") as z:
                    z.writestr("app.py", args[-1])
            case _:
                raise AssertionError(args)

    monkeypatch.setattr(git_source, "run_git", fake_git)

    def snapshot(commit):
        return sync(tmp_path, "https://github.com/example/repo", "main", commit)

    for value in ["f" * 39, "f" * 41, "f" * 63, "f" * 65, "z" * width]:
        with pytest.raises(git_source.InvalidCommit):
            snapshot(value)
    assert not calls
    for value, expected in [("", head), (previous.upper(), previous), (previous, previous)]:
        folder, rev = snapshot(value)
        assert folder.name == rev == expected
        assert (folder / "app.py").read_text() == expected
    assert [args[0] for args in calls].count("archive") == 2
    assert [args[0] for args in calls].count("fetch") == 2
    # Wrong format, non-ancestor and an object that peels to another ID.
    for value in ["a" * (40 if width == 64 else 64), "c" * width, "d" * width]:
        with pytest.raises(git_source.InvalidCommit):
            snapshot(value)
    assert [args[0] for args in calls].count("archive") == 2


def test_web_commit_format_error(tmp_path):
    c = ui(tmp_path)
    r = c.post(
        "/api/projects",
        json={
            "id": "bad",
            "repositories": [
                {"id": "repo", "url": "https://github.com/sample/repo", "commit": "abcd"}
            ],
        },
    )
    assert r.status_code == 422
    assert "SHA-256" in r.json()["detail"]
    assert not c.get("/api/projects").json()["projects"]
