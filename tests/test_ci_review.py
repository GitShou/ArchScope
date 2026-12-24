import json
from pathlib import Path

import pytest

from archscope.ci_review import difference, main, snapshot

BASE = "1" * 40
HEAD = "2" * 40


def scan(names, revision, wrong=False):
    return snapshot(
        {
            "metadata": {"partial": wrong},
            "edges": [
                {
                    "kind": "dependency",
                    "source_id": names[0],
                    "target_id": names[1],
                    "status": "active",
                }
            ],
            "nodes": {
                n: {"type": "secret", "expected": {"v": "secret-" + revision}} for n in names
            },
            "code_operations": [],
            "diagnostics": [{"scope": n, "code": "issue"} for n in names],
        },
        revision,
        10,
    )


def test_ci_diff():
    a, b = scan("ABC", BASE), scan("BX", HEAD)
    result = difference(a, b, BASE)
    assert result["resources"] == {"added": 1, "removed": 2, "changed": 1}
    assert result["relations"] == {"added": 1, "removed": 1, "changed": 0}
    assert result["diagnostics"] == {"added": 1, "removed": 2}
    assert "secret" not in json.dumps([a, b, result])
    for invalid in (
        None,
        {},
        [],
        a | {"partial": True},
        a | {"project": 11},
        a | {"diagnostics": {"x": -1}},
    ):
        assert "resources" not in difference(invalid, b, BASE)
    assert difference(a, b, HEAD)["status"] == "incompatible"
    assert difference(a, scan("BX", HEAD, True), BASE) == {"status": "partial"}


def test_ci_cli(tmp_path):
    target = tmp_path / "code"
    target.mkdir()
    (target / "main.tf").write_text(
        'resource "aws_s3_bucket" "private" { bucket="private-bucket" }'
    )
    out = tmp_path / "first"
    common = ["--repo", str(target), "--project", "123"]
    initial = [*common, "--sha", BASE, "--output", str(out)]
    assert main(initial) == 0
    assert main(initial) == 2
    args = [*common, "--sha", HEAD, "--base-sha", BASE, "--baseline", str(out / "baseline.json")]
    (target / "main.tf").write_text('resource "aws_s3_bucket" "private" { bucket="other-bucket" }')
    second = tmp_path / "second"
    assert main([*args, "--output", str(second)]) == 0
    report = json.loads((second / "review.json").read_text())
    assert report["review"]["resources"]["changed"] == 1
    assert not any("private" in p.read_text() for p in second.iterdir())
    assert (
        main(
            [
                *args[:-1],
                str(tmp_path / "missing"),
                "--output",
                str(tmp_path / "third"),
                "--fail-on-warning",
            ]
        )
        == 3
    )
    with pytest.raises(SystemExit):
        main([*initial, "--sha", "0" * 40])


def test_example_job():
    import yaml

    job = yaml.safe_load(
        (Path(__file__).parents[1] / "tools" / "gitlab-ci.yml").read_text("utf-8")
    )["archscope-review"]
    assert job["artifacts"]["access"] == "maintainer"
    assert job["artifacts"]["when"] == "on_success"
    assert "id_tokens" not in job and job["dependencies"] == []


@pytest.mark.parametrize(
    "bad",
    ["Resources:\n  Test: [", "Resources:\n  Test:\n    Typ: AWS::S3::Bucket", "truncated", None],
)
def test_unreadable_template_is_not_a_deletion(tmp_path, bad):
    repo = tmp_path / "example"
    repo.mkdir()
    source = repo / "t.yaml"
    source.write_text("Resources:\n  Test:\n    Type: AWS::S3::Bucket")
    (repo / "other.yaml").write_text("Resources:\n  Queue:\n    Type: AWS::SQS::Queue")
    args = ["--repo", str(repo), "--project", "7"]
    out = tmp_path / "new"
    assert main([*args, "--sha", BASE, "--output", str(tmp_path / "old")]) == 0
    if bad is None:
        source.unlink()
    else:
        source.write_text(bad)
    assert (
        main(
            [
                *args,
                "--sha",
                HEAD,
                "--output",
                str(out),
                "--base-sha",
                BASE,
                "--baseline",
                str(tmp_path / "old" / "baseline.json"),
            ]
        )
        == 0
    )
    summary = json.loads((out / "review.json").read_bytes())
    if bad is None:
        assert summary["review"]["resources"]["removed"] == 1
    else:
        assert summary["partial"]
        assert summary["review"] == {"status": "partial"}


def test_previous_partial_does_not_poison_next_baseline(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "bucket.yaml").write_text("Resources:\n  Test:\n    Type: AWS::S3::Bucket")
    old = tmp_path / "previous.json"
    old.write_text(json.dumps(scan("XY", BASE, True)))
    out = tmp_path / "current"
    assert (
        main(
            [
                "--repo",
                str(repo),
                "--project",
                "10",
                "--sha",
                HEAD,
                "--base-sha",
                BASE,
                "--baseline",
                str(old),
                "--output",
                str(out),
            ]
        )
        == 0
    )
    assert json.loads((out / "review.json").read_bytes())["review"] == {"status": "partial"}
    assert not json.loads((out / "baseline.json").read_bytes())["partial"]


@pytest.mark.parametrize("override", [{"version": True}, {"version": 1.0}, {"project": 10.0}])
def test_strict_baseline_header(override):
    assert difference(scan("AB", BASE) | override, scan("AB", HEAD), BASE) == {
        "status": "incompatible"
    }


def test_ci_report_and_html_use_the_same_partial_graph(tmp_path, monkeypatch):
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "q.yaml").write_text("Resources:\n  Test:\n    Type: AWS::SQS::Queue")
    source = repo / "bucket.yaml"
    source.write_text("Resources:\n  Bucket:\n    Type: AWS::S3::Bucket")
    args = ["--repo", str(repo), "--project", "10"]
    before = tmp_path / "old"
    assert main([*args, "--sha", BASE, "--output", str(before)]) == 0
    source.write_text("truncated")
    seen = []

    def capture(body, folder):
        assert folder == repo and body["level"] == "team"
        seen.append(body["graph"]["metadata"]["partial"])
        return b"<!doctype html>"

    monkeypatch.setattr("archscope.html_cli._render", capture)
    out = tmp_path / "now"
    assert (
        main(
            [
                *args,
                "--html",
                "--sha",
                HEAD,
                "--base-sha",
                BASE,
                "--baseline",
                str(before / "baseline.json"),
                "--output",
                str(out),
            ]
        )
        == 0
    )
    assert seen == [True] and (out / "index.html").is_file()
    assert json.loads((out / "review.json").read_bytes())["partial"]
