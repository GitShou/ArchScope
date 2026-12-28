"""Check a Windows package in a disposable profile without Python, npm or Node on PATH."""

import argparse
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def check_disconnected(package, scratch, previous=None):
    system = Path(os.environ["SystemRoot"])
    env = {
        "SystemRoot": str(system),
        "WINDIR": str(system),
        "PATH": str(system / "System32"),
        "USERPROFILE": str(scratch),
        "LOCALAPPDATA": str(scratch),
        "APPDATA": str(scratch),
        "TEMP": str(scratch),
        "TMP": str(scratch),
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_CONFIG_FILE": "NUL",
        "AWS_SHARED_CREDENTIALS_FILE": "NUL",
    }
    for name in ("python.exe", "node.exe", "npm.cmd"):
        if shutil.which(name, path=env["PATH"]):
            raise RuntimeError("Expected a tool-free search path")
    if not __debug__:
        raise RuntimeError("Run this verification with Python assertions enabled")
    root = scratch / "ArchScope offline"
    launcher = root / "ArchScope.exe"
    mcp = root / "ArchScope-MCP.exe"
    setup = package / "ArchScopeSetup.exe"
    args = ["--destination", str(root)]

    def run(*command, data=None, fail=False):
        proc = subprocess.run(
            command,
            check=False,
            cwd=scratch,
            capture_output=True,
            env=env if not data else {**env, "ARCHSCOPE_MCP_TOKEN": "x" * 43},
            input=data,
            timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if (proc.returncode == 0) == fail:
            raise RuntimeError(
                f"{Path(command[0]).name} failed {proc.returncode} "
                + proc.stderr.decode("utf-8", "replace")[-1200:]
            )
        return proc.stdout

    def active():
        return json.loads((root / "archscope-install.json").read_bytes())["current"]

    run((previous or package) / setup.name, *args)
    assert not mcp.exists() and not active()["mcp"]
    first = active()
    run(launcher, "--verify")
    run(launcher, "--check-runtime")
    print("Manual install and runtime dependencies verified", flush=True)

    source = scratch / "example"
    source.mkdir()
    (source / "stack.yml").write_text(
        "Resources:\n  Bucket: {Type: 'AWS::S3::Bucket'}\n", encoding="utf8"
    )
    output = scratch / "output"

    def check_cli():
        run(launcher, "--cli", "generate", "--repo", str(source), "--output", str(output))
        graph = json.loads((output / "architecture.json").read_text("utf-8"))
        assert [n["type"] for n in graph["nodes"].values()] == ["AWS::S3::Bucket"]

    def check_ui(*, check_guide: bool):
        exe = root / "versions" / active()["release"] / "ArchScopeApp.exe"
        verify_server(exe, env, source, scratch, check_guide=check_guide)

    check_cli()
    # A previous release may predate the guide or ship different content.
    check_ui(check_guide=previous is None)
    print("Local UI, manual edits and document output verified", flush=True)

    run(setup, *args, "--with-mcp")
    assert active()["mcp"] and first["release"] != active()["release"]
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    calls = [
        initialize,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    replies = [
        json.loads(line)
        for line in run(
            mcp, data=b"".join(json.dumps(c).encode() + b"\n" for c in calls)
        ).splitlines()
    ]
    assert len(replies[-1]["result"]["tools"]) == 5
    run(launcher, "--check-runtime")
    check_cli()
    check_ui(check_guide=True)
    print("Upgrade, offline guide, optional MCP handshake and analysis verified", flush=True)
    run(setup, *args, "--rollback")
    assert active() == first
    run(mcp, fail=True)
    run(launcher, "--verify")
    damaged = scratch / setup.name
    shutil.copyfile(setup, damaged)
    (scratch / "payload.zip").write_bytes(b"incomplete")
    run(damaged, *args, fail=True)
    assert active() == first
    check_cli()
    print("Rollback and refusal of a truncated update verified", flush=True)


def verify_server(exe, env, source, scratch, *, check_guide: bool):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cmd = [exe, "--port", str(port), "--repo", str(source), "--db", str(scratch / "history.sqlite")]
    with subprocess.Popen(
        cmd,
        cwd=scratch,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as app:
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if app.poll() is not None:
                    raise RuntimeError(app.stderr.read()[-1200:])
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                try:
                    conn.request("GET", "/")
                    reply = conn.getresponse()
                    page = reply.read()
                    assert reply.status == 200 and b"app.js" in page
                    token = re.search(b'name="session" content="(.*?)"', page)[1]
                    if check_guide:
                        verify_guide(conn)
                    verify_manual(port, token.decode("ascii"))
                    return
                except ConnectionRefusedError:
                    time.sleep(0.3)
                finally:
                    conn.close()
            raise TimeoutError("local UI did not start")
        finally:
            if app.poll() is None:
                app.terminate()
                app.wait(timeout=10)


def verify_guide(conn: http.client.HTTPConnection) -> None:
    guide = Path(__file__).resolve().parents[1] / "docs" / "ArchScope-Guide.html"
    conn.request("GET", "/guide.html")
    reply = conn.getresponse()
    assert reply.status == 200 and reply.headers.get_content_type() == "text/html"
    assert reply.read() == guide.read_bytes(), "Offline guide differs from source"


def verify_manual(port, token):
    def request(method, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        headers = {"x-archscope": token, "content-type": "application/json"}
        try:
            conn.request(method, path, json.dumps(data) if data else None, headers)
            reply = conn.getresponse()
            if reply.status != 200:
                raise RuntimeError(f"{method} {path}: {reply.status}")
            return reply.read()
        finally:
            conn.close()

    for asset in ("app.css", "app.js"):
        assert request("GET", "/" + asset)
    run_id = json.loads(request("POST", "/api/runs"))["id"]
    url = f"/api/runs/{run_id}"
    nodes = json.loads(request("GET", url))["nodes"]
    assert len(nodes) == 1
    key = next(iter(nodes))
    note = {"node": key, "label": "Bucket", "note": "offline"}
    request("PUT", url + "/annotation", note)
    changed = json.loads(request("GET", url))["nodes"][key]
    assert changed["annotation"]["note"] == "offline"

    drawing = {
        "title": "Offline",
        "depth": 4,
        "nodes": [{"id": "n1", "name": "Bucket", "type": changed["type"], "x": 30, "y": 20}],
        "edges": [],
    }
    data = {"diagrams": [drawing], "format": "zip", "paper": "A4", "level": "local"}
    with ZipFile(BytesIO(request("POST", url + "/documents", data))) as archive:
        assert {Path(n).suffix for n in archive.namelist()} == {".pptx", ".docx", ".xlsx", ".pdf"}
        assert archive.testzip() is None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Run on Windows")
    with TemporaryDirectory(prefix="archscope-verify-") as temp:
        check_disconnected(
            args.package.resolve(),
            Path(temp).resolve(),
            args.previous.resolve() if args.previous else None,
        )


if __name__ == "__main__":
    main()
