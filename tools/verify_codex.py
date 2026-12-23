"""Explicit personal Codex smoke test. Uses a disposable database and a synthetic fixture."""

import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from archscope.assist import prepare
from archscope.cli import analyze_project
from archscope.cloud import Options, execute
from archscope.providers import environment
from archscope.web import create_app


def run(base: Path, live: bool):
    environment("personal")
    fixture = Path(__file__).resolve().parents[1] / "examples" / "ai-demo"
    app = create_app(fixture, None, base / "history.sqlite", 8765, base, deployment="personal")
    opts = {"mode": "local", "ai": True, "provider": "codex" if live else "mock", "ai_timeout": 90}
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        token = re.search('name="session" content="(.*?)"', client.get("/").text)
        if not token:
            raise RuntimeError("session")
        client.headers.update({"x-archscope": token[1]})

        def post(url, body):
            r = client.post("/api/" + url, json=body)
            r.raise_for_status()
            return r.json()

        preview = post("preview", opts)
        if preview["requests"] != [
            {"from": "n0", "to": "n1", "operation": "PutItem", "evidence_ids": ["e0"]}
        ]:
            raise RuntimeError("unexpected demo")
        for i, extra in enumerate(
            [
                {},
                {},
                {
                    "investigation": True,
                    "rounds": 2,
                    "instruction": "コードからDBへの書き込みを調査",
                },
            ],
            1,
        ):
            post("runs", opts | extra)
            url = f"/api/runs/{i}"
            data = client.get(url).json()
            inv = data.get("investigation", {})
            usage = data["ai_usage"]
            print(
                json.dumps(
                    {
                        "run": i,
                        "attempts": usage["api_attempts"],
                        "cache": usage.get("cache_hit"),
                        "tokens": [usage.get("input_tokens"), usage.get("output_tokens")],
                        "ops": [o["operation"] for o in data["inferred"]],
                        "actions": [h["action"] for h in inv.get("history", [])],
                        "reason": inv.get("reason"),
                        "diagnostics": [d["code"] for d in data["diagnostics"]],
                    }
                ),
                flush=True,
            )
            if data["diagnostics"] or (i == 2 and not usage.get("cache_hit")):
                raise RuntimeError("provider or cache")
            if data["inferred"]:
                for decision in ("approved", "rejected", "pending"):
                    client.put(url + "/review/0", json={"decision": decision}).raise_for_status()
                    if client.get(url).json()["inferred"][0].get("decision", "pending") != decision:
                        raise RuntimeError("review")
                print("review ok", flush=True)


def matrix(folder, live):
    """Use disposable source fixtures. No real AWS sessions."""
    environment("personal")
    base = folder / "matrix"
    base.mkdir()
    path = base / "template.yaml"
    template = """Resources:
  Storage: {Type: 'AWS::S3::Bucket'}
  Queue: {Type: 'AWS::SQS::Queue'}
  Table: {Type: 'AWS::DynamoDB::Table'}
  Function:
    Type: AWS::Lambda::Function
    Properties:
      Handler: app.handler
      Environment:
        Variables:
          DATA: !Ref Storage
          JOB: !Ref Queue
          ROW: !Ref Table
"""
    path.write_text(template)
    (base / "app.py").write_text("""def handler(event,context):
    context.db.put_item(Item=event)
    context.db.get_item(Key=event)
    context.storage.get_object(Key=event)
    context.storage.put_object(Key=event)
    context.queue.send_message(MessageBody=event)
""")
    opts = Options(mode="local", provider="codex" if live else "mock", ai=True, ai_timeout=90)
    data = analyze_project(base, None, preview=True)
    requests = prepare(data["candidates"])
    expected = ["GetItem", "GetObject", "PutItem", "PutObject", "SendMessage"]
    if sorted(p["operation"] for p in requests) != expected:
        raise RuntimeError("fixture")
    execute(data, opts, opts.check("personal"), base)
    print("matrix", sorted(p["operation"] for p in data["inferred"]), data["ai_usage"], flush=True)
    if data["diagnostics"]:
        raise RuntimeError("provider")
    path.write_text(
        template.replace(
            "          DATA: !Ref Storage",
            "          DATA: !Ref Storage\n          SECOND: !Ref Second",
        ).replace("  Queue:", "  Second: {Type: 'AWS::S3::Bucket'}\n  Queue:")
    )
    negative = analyze_project(base, None, preview=True)
    if any(r["operation"].endswith("Object") for r in negative["candidates"]):
        raise RuntimeError("ambiguous bucket")
    print("ambiguous bucket excluded", flush=True)
    data = {
        "nodes": {"r": {"type": "AWS::RDS::DBCluster"}},
        "inventory": {"calls": 0},
        "comparison": [{"node": "r", "id": "fake-cluster", "status": "present"}],
        "diagnostics": [],
    }
    api = Mock()
    api.get_caller_identity.return_value = {"Account": "000000000000"}
    api.describe_db_clusters.return_value = {
        "DBClusters": [{"DBClusterMembers": [{}, {}], "MultiAZ": True}]
    }
    check = opts.model_copy(
        update={
            "account": "000000000000",
            "region": "us-east-1",
            "instruction": "DB 構成の調査",
            "investigation": True,
            "rounds": 2,
        }
    )
    with patch("boto3.Session") as session:
        session.return_value.client.return_value = api
        execute(data, check, check.check("personal"), base)
    inv = data["investigation"]
    print(
        "synthetic AWS",
        inv["reason"],
        [h["action"] for h in inv["history"]],
        data["ai_usage"],
        flush=True,
    )
    if data["diagnostics"] or len(inv["history"]) > 1:
        raise RuntimeError("investigation")
    if inv["history"]:
        api.describe_db_clusters.assert_called_once_with(DBClusterIdentifier="fake-cluster")
        if inv["history"][0]["result"]["members"] != 2:
            raise RuntimeError("observation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live", action="store_true", help="Use personal ChatGPT login for the synthetic demo"
    )
    parser.add_argument(
        "--matrix", action="store_true", help="Check five operations and synthetic RDS instead"
    )
    args = parser.parse_args()
    with (
        TemporaryDirectory() as temp,
        patch("boto3.Session", side_effect=AssertionError("AWS disabled")),
    ):
        (matrix if args.matrix else run)(Path(temp), args.live)
