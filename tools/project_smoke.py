"""Exercise the built project manager on loopback with a temporary catalog and Edge."""

import argparse
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import uvicorn

from archscope.web import create_app

MARKERS = ("PRIVATE_DIAGRAM_MARKER", "PRIVATE_ROLE_MARKER", "UNSAVED_PROPOSAL_MARKER")


class CheckLogs(logging.Handler):
    """Count leaks without printing or recording the message."""

    leaked = False

    def emit(self, record):
        text = self.format(record)
        if any(marker in text for marker in MARKERS):
            self.leaked = True


def sample_inventory(account, region, profile, limit, **kwargs):
    """The mock sits above boto3 so an unexpected real session still fails the test."""
    assert (account, region, profile) == ("123456789012", "ap-northeast-1", "changed")
    kind = "AWS::S3::Bucket"
    function = "AWS::Lambda::Function"
    return {
        "account": account,
        "region": region,
        "source": "live",
        "timestamp": "2026-01-01T01:23:45Z",
        "calls": 2,
        "coverage": {kind: "complete", function: "complete", "AWS::SQS::Queue": "partial"},
        "items": [
            {"type": kind, "id": "archscope-sample-files", "properties": {}},
            {"type": function, "id": "archscope-test-worker", "properties": {"MemorySize": 512}},
        ],
        "registrations": [],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow", action="store_true", help="exercise source and history navigation")
    parser.add_argument("--sources", type=Path, help="also verify the pinned local excerpts")
    parser.add_argument("--baseline", action="store_true", help="count prior navigation costs")
    args = parser.parse_args()
    if (args.sources or args.baseline) and not args.workflow:
        parser.error("--sources and --baseline require --workflow")
    with (
        TemporaryDirectory() as temp,
        patch("boto3.Session", side_effect=AssertionError("AWS")) as aws,
        patch("archscope.profile_check.verify_profile", return_value=False),
        patch("archscope.cloud.collect", side_effect=sample_inventory) as inventory,
        patch("archscope.projects.choose_folder") as pick,
    ):
        repo = Path(temp).resolve()
        os.environ["LOCALAPPDATA"] = temp
        script = Path(__file__).with_suffix(".cjs")
        if args.workflow:
            from verify_complex import DOCS, prepare

            script = script.with_name("workflow_smoke.cjs")
            if args.sources:
                prepare(args.sources.resolve(), repo)
            else:
                shutil.copytree(DOCS / "fixtures" / "legacy-orders", repo / "legacy-orders")
        (repo / "site").mkdir()
        (repo / "site/stacks.yaml").write_text(
            """Resources:
   Files:
     Type: AWS::S3::Bucket
     Properties:
       BucketName: archscope-sample-files
   Queue:
     Type: AWS::SQS::Queue
   App:
     Type: AWS::Lambda::Function
     Properties:
       FunctionName: archscope-test-worker
       MemorySize: 256
   BucketPolicy:
     Type: AWS::S3::BucketPolicy
     Properties:
       Bucket: !Ref Files
 """,
            encoding="utf8",
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            app = create_app(
                repo,
                None,
                repo / "runs.db",
                port,
                Path("src/archscope/static").resolve(),
                workspace_root=repo,
                launcher=True,
            )
            # Only substitute the native dialog. Wait for a real disconnect
            # from Edge on both abort and reload before allowing another pick.
            dialog_open = threading.Event()

            def choose(cancel):
                if pick.call_count == 1:
                    return ""
                if pick.call_count == 4:
                    return str(repo / "site")
                dialog_open.set()
                assert cancel.wait(8), "browser left a native picker behind"
                dialog_open.clear()
                return ""

            pick.side_effect = choose

            @app.get("/test-picker-open")
            def picker_open():
                return dialog_open.is_set()

            server = uvicorn.Server(
                uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
            )
            audit = CheckLogs()
            logging.getLogger().addHandler(audit)
            logging.getLogger("uvicorn").addHandler(audit)
            logging.getLogger("archscope").setLevel(logging.DEBUG)
            th = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            th.start()
            try:
                for i in range(100):
                    if server.started:
                        break
                    time.sleep(0.05)
                if not server.started:
                    raise RuntimeError("Server startup failed")
                result = subprocess.run(
                    [
                        "node", str(script), str(port), sys.executable,
                        *(["--public"] if args.sources else []),
                        *(["--baseline"] if args.baseline else []),
                    ],
                    check=False,
                    timeout=150,
                )
            finally:
                server.should_exit = True
                th.join(5)
        assert not audit.leaked, "unexpected private value in logs"
        assert not aws.called
        if result.returncode == 0:
            assert pick.call_count == (4 if os.name == "nt" and not args.workflow else 0)
            # Alpha's initial run and reanalysis, then beta's opted-in reanalysis.
            assert inventory.call_count == (0 if args.workflow else 3), inventory.call_count
        sys.exit(result.returncode)
