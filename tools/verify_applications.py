"""Review four pinned public call sites and synthetic SDK and IaC cases without AWS."""

import argparse
import json
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from archscope.assist import prepare, with_review
from archscope.benchmark import MANIFEST, download
from archscope.cli import analyze_project
from archscope.cloud import Options, execute
from archscope.investigate import inspect_source
from archscope.providers import environment


def run(base, live):
    environment("personal")
    for case in MANIFEST["cases"]:
        if "php_files" not in case:
            continue
        archive = download(case, Path(tempfile.gettempdir()) / "archscope-public", True)
        with zipfile.ZipFile(archive) as z:
            for file, _, _ in case["checks"]:
                if file in ("config-dist.php", "wp-config-sample.php"):
                    continue
                (member,) = [p for p in z.namelist() if p.partition("/")[2] == file]
                (base / Path(file).name).write_bytes(z.read(member))
    bodies = {
        "handlerphp.php": "<?php function handle(){return $client->getObject(['Key'=>'PRIVATE']);}",
        "handlerjs.js": "export const handle=async()=>queue.sendMessage({MessageBody:'PRIVATE'});",
        "handlerts.ts": "export function handle():void{db.send(new PutItemCommand({Item:'PRIVATE'}));}",
    }
    template = {"Resources": {}}
    for name, kind in zip(bodies, ["S3::Bucket", "SQS::Queue", "DynamoDB::Table"], strict=True):
        (base / name).write_text(bodies[name])
        module = Path(name).stem
        template["Resources"][module] = {"Type": "AWS::" + kind}
        template["Resources"]["Func" + module] = {
            "Type": "AWS::Lambda::Function",
            "Properties": {
                "Handler": module + ".handle",
                "Environment": {"Variables": {"DEST": {"Ref": module}}},
            },
        }
    (base / "template.json").write_text(json.dumps(template))
    (base / "main.tf").write_text(
        'resource "aws_vpc" "main" { count=2 }\nresource "aws_subnet" "app" { vpc_id=aws_vpc.main[0].id }'
    )
    data = analyze_project(base, None, preview=True)
    data = with_review(data, base)
    requests = prepare(data["candidates"])
    counts = Counter(q["operation"] for q in requests)
    print("local candidates", counts, flush=True)
    if counts != Counter(
        GetObject=1, PutItem=1, SendMessage=1, DynamicHTTP=2, DynamicDB=2, TerraformReference=1
    ):
        raise RuntimeError("unexpected candidate set")
    for item in data["candidates"]:
        inspect_source(base, item)
    if any(s in json.dumps(requests) for s in ["PRIVATE", "handler", "php", "main.tf"]):
        raise RuntimeError("privacy")
    before = list(data["diagnostics"])
    static = json.dumps(data["edges"], sort_keys=True)
    opts = Options(mode="local", provider="codex" if live else "mock", ai=True, ai_timeout=90)
    execute(data, opts, opts.check("personal"), base)
    print("review", Counter(i["operation"] for i in data["inferred"]), data["ai_usage"])
    if data["diagnostics"] != before or json.dumps(data["edges"], sort_keys=True) != static:
        raise RuntimeError("unexpected diagnostic or static graph mutation")
    print("static edges unchanged", len(data["edges"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    with (
        tempfile.TemporaryDirectory() as temp,
        patch("boto3.Session", side_effect=AssertionError("AWS disabled")),
    ):
        run(Path(temp).resolve(), parser.parse_args().live)
