"""Exercise the built project manager on loopback with a temporary catalog and Edge."""

import os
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

if __name__ == "__main__":
    with (
        TemporaryDirectory() as temp,
        patch("boto3.Session", side_effect=AssertionError("AWS")) as aws,
    ):
        repo = Path(temp).resolve()
        os.environ["LOCALAPPDATA"] = temp
        (repo / "site").mkdir()
        (repo / "site/stacks.yaml").write_text(
            """Resources:
   Files:
     Type: AWS::S3::Bucket
   Queue:
     Type: AWS::SQS::Queue
   App:
     Type: AWS::Lambda::Function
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
                deployment="personal",
                workspace_root=repo,
                launcher=True,
            )
            server = uvicorn.Server(
                uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
            )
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
                    ["node", str(Path(__file__).with_suffix(".cjs")), str(port)],
                    check=False,
                    timeout=90,
                )
            finally:
                server.should_exit = True
                th.join(5)
        assert not aws.called
        sys.exit(result.returncode)
