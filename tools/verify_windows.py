"""Verify a trusted portable Windows ZIP in a disposable, tool-free profile."""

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


def unpack(package: Path, destination: Path) -> Path:
    with ZipFile(package) as archive:
        names = set()
        for entry in archive.infolist():
            path = Path(entry.filename)
            assert path.parts and path.parts[0] == "ArchScope" and ".." not in path.parts
            assert path.as_posix() == entry.filename.rstrip("/") and ":" not in entry.filename
            assert path not in names
            names.add(path)
        archive.extractall(destination)
    root = destination / "ArchScope"
    for name in ("ArchScope.exe", "manifest.json", "_internal/archscope/static/app.js"):
        assert (root / name).is_file(), name
    for name in ("ArchScopeSetup.exe", "payload.zip", "archscope-install.json", "data"):
        assert not (root / name).exists(), name
    return root


def check_disconnected(package: Path, scratch: Path):
    system = Path(os.environ["SystemRoot"])
    profile = scratch / "profile"
    profile.mkdir()
    env = {
        "SystemRoot": str(system),
        "WINDIR": str(system),
        "PATH": str(system / "System32"),
        "USERPROFILE": str(profile),
        "LOCALAPPDATA": str(profile),
        "APPDATA": str(profile),
        "TEMP": str(scratch),
        "TMP": str(scratch),
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_CONFIG_FILE": "NUL",
        "AWS_SHARED_CREDENTIALS_FILE": "NUL",
    }
    for name in ("python.exe", "node.exe", "npm.cmd", "aws.exe"):
        if shutil.which(name, path=env["PATH"]):
            raise RuntimeError("Expected a tool-free search path")
    if not __debug__:
        raise RuntimeError("Run this verification with Python assertions enabled")
    root = unpack(package, scratch / "展開 1")
    launcher = root / "ArchScope.exe"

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

    run(launcher, "--verify")
    run(launcher, "--check-runtime")
    print("Portable ZIP and runtime dependencies verified", flush=True)

    source = scratch / "example"
    source.mkdir()
    (source / "stack.yml").write_text(
        "Resources:\n  Bucket: {Type: 'AWS::S3::Bucket'}\n", encoding="utf8"
    )
    # Relative CLI paths must still resolve against the caller's working directory.
    run(launcher, "--cli", "generate", "--repo", source.name, "--output", "output")
    graph = json.loads((scratch / "output/architecture.json").read_text("utf-8"))
    assert [n["type"] for n in graph["nodes"].values()] == ["AWS::S3::Bucket"]
    run_id = verify_server(launcher, env, source, scratch)
    assert (root / "data/history.sqlite").stat().st_size > 0
    print("CLI, local UI, guide, manual edits and document output verified", flush=True)

    moved = root.rename(scratch / "移動後 ArchScope")
    launcher = moved / "ArchScope.exe"
    run(launcher, "--verify")
    verify_server(launcher, env, source, scratch, saved_run=run_id)
    assert not root.exists()
    print("History and annotations survived relocation", flush=True)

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
            launcher,
            "--mcp",
            "--port",
            "8765",
            data=b"".join(json.dumps(c).encode() + b"\n" for c in calls),
        ).splitlines()
    ]
    assert [reply["id"] for reply in replies] == [1, 2]
    assert replies[0]["result"]["serverInfo"]["name"] == "archscope-diagram"
    assert len(replies[1]["result"]["tools"]) == 5
    print("Optional MCP handshake verified", flush=True)

    asset = moved / "_internal/archscope/static/app.js"
    original = asset.read_bytes()
    asset.write_bytes(b"incomplete")
    run(launcher, "--verify", fail=True)
    asset.write_bytes(original)
    run(launcher, "--verify")
    assert not (profile / "Programs/ArchScope").exists()
    assert not (profile / "ArchScope").exists()
    assert not (scratch / "history.sqlite").exists()
    assert not (scratch / "data").exists()
    print("Corrupt asset rejected, no legacy install or profile storage", flush=True)


def verify_server(exe, env, source, scratch, *, saved_run: int | None = None) -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cmd = [exe, "--port", str(port), "--repo", str(source)]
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
                    # A cold Windows start may time out before the port is listening.
                    # Retry connection setup only. Never replay an HTTP operation.
                    try:
                        conn.connect()
                    except (ConnectionRefusedError, TimeoutError):
                        time.sleep(0.3)
                        continue
                    conn.request("GET", "/")
                    reply = conn.getresponse()
                    page = reply.read()
                    assert reply.status == 200 and b"app.js" in page
                    token = re.search(b'name="session" content="(.*?)"', page)[1]
                    verify_guide(conn)
                    return verify_manual(port, token.decode("ascii"), saved_run)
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


def verify_manual(port: int, token: str, saved_run: int | None) -> int:
    def request(method, path, data=None, *, expected=200):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        headers = {"x-archscope": token, "content-type": "application/json"}
        try:
            conn.request(method, path, json.dumps(data) if data else None, headers)
            reply = conn.getresponse()
            if reply.status != expected:
                raise RuntimeError(f"{method} {path}: {reply.status}")
            return reply.read()
        finally:
            conn.close()

    for asset in ("app.css", "app.js"):
        assert request("GET", "/" + asset)
    if saved_run is not None:
        nodes = json.loads(request("GET", f"/api/runs/{saved_run}"))["nodes"]
        assert len(nodes) == 1
        assert next(iter(nodes.values()))["annotation"]["note"] == "offline"
        return saved_run
    # The isolated user has no CLI or AWS settings. Check that the portable
    # UI receives an actionable setup error and local analysis still works.
    missing = request(
        "POST",
        "/api/aws/profile-check",
        {"account": "123456789012", "profile": "demo", "region": "ap-northeast-1"},
        expected=422,
    )
    assert "AWS CLI v2" in json.loads(missing)["detail"]
    run_id = json.loads(request("POST", "/api/runs"))["id"]
    assert isinstance(run_id, int)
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
    return run_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Portable ZIP from tools/build_windows.py")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Run on Windows")
    if args.package.suffix.lower() != ".zip" or not args.package.is_file():
        parser.error("Pass the portable ZIP file")
    with TemporaryDirectory(prefix="archscope-verify-") as temp:
        check_disconnected(args.package.resolve(), Path(temp).resolve())


if __name__ == "__main__":
    main()
