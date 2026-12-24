"""Measure four actual local Web jobs on a generated 30-repository project."""

import argparse
import gc
import hashlib
import json
import os
import platform
import re
import sqlite3
import sys
import time
import tracemalloc
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from archscope.web import create_app

REPOS = 30
API = "/p/scale/api/"


def template(i, changed=False):
    name = "Updated" if changed else "Orders"
    return f"""Resources:
  {name}:
    Type: AWS::S3::Bucket
    Properties:
      BucketName: orders-{i}
  Policy:
    Type: AWS::S3::BucketPolicy
    Properties:
      Bucket: !Ref {name}
"""


def prepare(root, total, sources):
    repos = []
    for i in range(REPOS):
        name = f"site{i:02}"
        repos.append({"id": name, "path": name})
        path = root / name
        path.mkdir()
        for n in range(i, 100, REPOS):
            (path / f"stack{n}.yml").write_text(template(n), encoding="utf8")
        for n in range(i, 900, REPOS):
            (path / f"source{n}.ts").write_text(f"export const order{n} = {n};\n", encoding="utf8")
        for n in range(i, total - 1000, REPOS):
            if sources:
                (path / f"item{n}.ts").write_text(f"export const item{n} = {n};\n", encoding="utf8")
            else:
                (path / f"item{n}.txt").write_bytes(b"fixture\n")
    assert sum(len(list((root / r["path"]).iterdir())) for r in repos) == total
    return repos


def emit(**row):
    print(json.dumps(row, sort_keys=True), flush=True)


def measure(client, db, phase):
    gc.collect()
    tracemalloc.reset_peak()
    before = tracemalloc.get_traced_memory()[0]
    start = time.perf_counter()
    key = (
        client.post(API + "jobs", json={"mode": "local", "ai": False})
        .raise_for_status()
        .json()["job"]
    )
    while True:
        state = client.get(API + "jobs/" + key).raise_for_status().json()
        if state["status"] != "running":
            break
        time.sleep(0.1)
    duration = time.perf_counter() - start
    peak = tracemalloc.get_traced_memory()[1]
    assert state["status"] == "completed", state.get("code")
    with closing(sqlite3.connect(db)) as conn:
        raw = conn.execute("SELECT data FROM runs WHERE id=?", (state["run"],)).fetchone()[0]
    data = json.loads(raw)
    assert not data["metadata"].get("partial")
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    key = hashlib.sha256(canonical).hexdigest()
    info = client.get(API + "cache").raise_for_status().json()
    emit(
        phase=phase,
        seconds=round(duration, 3),
        peak_mib=round(peak / 2**20, 2),
        extra_mib=round((peak - before) / 2**20, 2),
        nodes=len(data["nodes"]),
        edges=len(data["edges"]),
        diagnostics=len(data["diagnostics"]),
        analysed=state["analysed"],
        reused=state["reused"],
        iac_hits=state.get("iac_hits", 0),
        graphs=info["graphs"],
        graph_mib=round(info["bytes"] / 2**20, 2),
        hash=key[:12],
    )
    return key, state


def run(root, total, sources):
    start = time.perf_counter()
    repos = prepare(root, total, sources)
    emit(
        phase="prepared",
        seconds=round(time.perf_counter() - start, 3),
        files=total,
        repositories=len(repos),
        typescript=total - 100 if sources else 900,
        templates=100,
        platform=sys.platform,
        version=platform.version(),
        cpu=os.cpu_count(),
        python=platform.python_version(),
    )
    db = root / "history.db"
    server = create_app(
        root, None, db, 8765, root, launcher=True, workspace_root=root, deployment="unified"
    )
    with TestClient(server, base_url="http://127.0.0.1:8765") as ui:
        ui.headers["X-Archscope"] = re.search('name="session" content="(.*?)"', ui.get("/").text)[1]
        ui.post("/api/projects", json={"id": "scale", "repositories": repos}).raise_for_status()
        tracemalloc.start()
        try:
            original, _ = measure(ui, db, "initial")
            same, warm = measure(ui, db, "same")
            (root / "site00" / "stack0.yml").write_text(template(0, True), encoding="utf8")
            changed, incremental = measure(ui, db, "changed")
            ui.delete(API + "cache").raise_for_status()
            full, cold = measure(ui, db, "full")
        finally:
            tracemalloc.stop()
        assert original == same and original != changed and changed == full
        assert warm["reused"] == REPOS
        assert incremental["reused"] == REPOS - 1 and incremental.get("iac_hits") == 3
        assert cold["analysed"] == REPOS and not cold.get("iac_hits")
        emit(phase="verified", matched=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--files", type=int, default=100000, help="1000 to 100000 including 100 templates"
    )
    parser.add_argument(
        "--sources", action="store_true", help="generate TypeScript instead of text filler"
    )
    opts = parser.parse_args()
    if not 1000 <= opts.files <= 100000:
        parser.error("--files must be in [1000,100000]")
    with (
        patch("boto3.Session", side_effect=AssertionError("unexpected AWS")),
        patch("archscope.cloud.enrich", side_effect=AssertionError("unexpected AI")),
        TemporaryDirectory(prefix="archscope-scale-") as temp,
    ):
        root = Path(temp).resolve()
        run(root, opts.files, opts.sources)
    assert not root.exists()
    emit(phase="removed")


if __name__ == "__main__":
    main()
