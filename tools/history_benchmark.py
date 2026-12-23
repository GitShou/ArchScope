"""Run browser history timings against a disposable local database."""

import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

import uvicorn

from archscope import web


def main():
    with tempfile.TemporaryDirectory() as temp, socket.socket() as sock:
        base = Path(temp).resolve()
        db = base / "test.sqlite"
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app = web.create_app(base, None, db, port, Path(web.__file__).parent / "static")
        scope = hashlib.sha256(json.dumps([str(base), "None", "None", "None"]).encode()).hexdigest()
        if web.environment(None) == "personal":
            scope = "personal:" + scope
        nodes = {
            f"n{i}": {
                "id": f"n{i}",
                "logical_id": f"worker{i}",
                "repository": f"repo{i % 30}",
                "type": "AWS::Lambda::Function" if i % 2 else "AWS::DynamoDB::Table",
                "source": {"template": "synthetic.tf", "line": i + 1},
            }
            for i in range(10000)
        }
        edges = [
            {
                "source_id": f"n{i % 10000}",
                "target_id": f"n{(i + 1 + i // 10000 * 2) % 10000}",
                "status": "confirmed",
                "kind": "DATA_ACCESS",
            }
            for i in range(50000)
        ]
        with closing(sqlite3.connect(db)) as c, c:
            for i in range(2):
                nodes["n1"]["type"] = "AWS::S3::Bucket" if i == 0 else "AWS::Lambda::Function"
                data = json.dumps(
                    {"nodes": nodes, "edges": edges, "diagnostics": [], "code_operations": []}
                )
                c.execute(
                    "INSERT INTO runs(scope,stamp,count,partial,data) VALUES(?,?,?,?,?)",
                    (scope, "2026-01-01", len(nodes), 0, data),
                )
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", proxy_headers=False))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError
            subprocess.run(
                ["node", str(Path(__file__).with_name("ui-benchmark.cjs"))],
                env={**os.environ, "HISTORY_PORT": str(port)},
                check=True,
                timeout=180,
            )
        finally:
            server.should_exit = True
            worker.join(10)


if __name__ == "__main__":
    main()
