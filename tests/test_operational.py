import json

from archscope.cli import analyze_project


def test_deployment(tmp_path):
    (tmp_path / "app.yml").write_text("""apiVersion: v1
kind: Service
metadata: {name: api}
spec: {selector: {app: api}}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: app}
spec: {template: {metadata: {labels: {app: api, version: v1}}}}
---
apiVersion: v1
kind: Pod
metadata: {name: other, namespace: dev, labels: {app: api}}
""")
    (tmp_path / "Chart.yaml").write_text("name: demo\ndependencies: [{name: db}]")
    (tmp_path / "play.yml").write_text("- hosts: all\n  roles: [web]")
    (tmp_path / "run.sh").write_text("aws s3 cp SECRET\n# docker push SECRET")
    (tmp_path / "run.ps1").write_text("Get-S3Bucket -Name SECRET")
    g = analyze_project(tmp_path, None)
    assert sorted(e["kind"] for e in g["edges"]) == [
        "CHART",
        "DECLARES",
        "DECLARES",
        "ROLE",
        "SELECTOR",
    ]
    assert "SECRET" not in json.dumps(g)
