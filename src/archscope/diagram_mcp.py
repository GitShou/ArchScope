"""MCP over stdio. The only transport target is the existing ArchScope loopback server."""

import argparse
import http.client
import json
import os
import re
import secrets
import sys
from functools import partial

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .diagram_grant import (
    TOOLS,
    Bridge,
    Discard,
    Poll,
    Render,
    Revoke,
    Share,
    authorized,
    check,
)

_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_REQUEST = 128 * 1024
_RESPONSE = 512 * 1024
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_ERROR = "図の共有期限、選択範囲、提案の状態、指定した操作を確認してください。"


def _encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii")


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _decode(data):
    return json.loads(data.decode("utf8"), object_pairs_hook=_object)


async def _body(request: Request, limit: int):
    check(request.headers.get("content-type", "").split(";")[0].strip() == "application/json")
    raw = bytearray()
    async for chunk in request.stream():
        check(len(raw) + len(chunk) <= limit, 413)
        raw.extend(chunk)
    try:
        value = _decode(raw)
    except (ValueError, RecursionError):
        raise HTTPException(422, _ERROR) from None
    check(isinstance(value, dict))
    return value


def register(app, *, bridge=None, db=None, scope=None, view_key=None, active=None):
    """Install the bearer-only parent route, or the session-protected project UI routes."""
    if bridge is None:
        bridge = Bridge()

        @app.post("/mcp-bridge", include_in_schema=False)
        async def dispatch(request: Request):
            auth = request.headers.get("authorization", "")
            client = request.headers.get("x-archscope-client", "")
            check("origin" not in request.headers and auth.startswith("Bearer "), 403)
            token = auth[7:]
            check(_TOKEN.fullmatch(token) and _TOKEN.fullmatch(client), 403)
            payload = await _body(request, _REQUEST)
            check(set(payload) == {"tool", "arguments"} and isinstance(payload["tool"], str))
            check(isinstance(payload["arguments"], dict))
            try:
                return await run_in_threadpool(
                    bridge.call, token, client, payload["tool"], payload["arguments"]
                )
            except (ValueError, TypeError, RecursionError, OverflowError):
                raise HTTPException(422, _ERROR) from None

        return bridge

    if not (db and scope and view_key and active):
        raise ValueError("project context")
    owner = object()
    current = partial(authorized, db, scope, view_key, active)

    def endpoint(model):
        async def serve(request: Request):
            raw = await _body(request, 2 * 1024**2)
            try:
                body = model.model_validate(raw)
                return await run_in_threadpool(bridge.browser, owner, body, current)
            except (ValueError, TypeError, RecursionError, OverflowError):
                raise HTTPException(422, _ERROR) from None

        return serve

    for model in (Share, Poll, Render, Revoke, Discard):
        path = "/api/mcp/" + model.__name__.lower()
        app.post(path, include_in_schema=False)(endpoint(model))
    return bridge


class Loopback:
    def __init__(self, port: int, token: str):
        self.port = port
        self.token = token
        self.client = secrets.token_urlsafe(32)

    def __call__(self, tool: str, arguments: dict) -> dict:
        # No discovery, redirects, proxy settings, session cookies or URL parameters.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                "/mcp-bridge",
                body=_encode({"tool": tool, "arguments": arguments}),
                headers={
                    "Authorization": "Bearer " + self.token,
                    "X-Archscope-Client": self.client,
                    "Content-Type": "application/json",
                },
            )
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError
            data = response.read(_RESPONSE + 1)
            if len(data) > _RESPONSE:
                raise ValueError
            value = _decode(data)
            if not isinstance(value, dict):
                raise TypeError
            return value
        finally:
            conn.close()


def _error(ident, code, message):
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


class Session:
    def __init__(self, call):
        self.call = call
        self.initialized = False
        self.ready = False
        self.attached = False

    def request(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Invalid request")
        ident = message.get("id")
        method = message.get("method")
        params = message.get("params", {})
        if not isinstance(method, str):
            return _error(None, -32600, "Invalid request")
        if "id" not in message:
            if method == "notifications/initialized" and self.initialized:
                self.ready = True
            return None
        if type(ident) not in (int, str) or len(str(ident)) > 128:
            return _error(None, -32600, "Invalid request")
        if not isinstance(params, dict):
            return _error(ident, -32602, "Invalid parameters")
        if method == "initialize" and not self.initialized:
            requested = params.get("protocolVersion")
            if not isinstance(requested, str):
                return _error(ident, -32602, "Invalid parameters")
            self.initialized = True
            result = {
                "protocolVersion": requested if requested in _PROTOCOLS else _PROTOCOLS[0],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "archscope-diagram", "version": "1.0.0"},
            }
        elif method == "ping":
            result = {}
        elif not self.ready:
            return _error(ident, -32600, "Initialize first")
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": name,
                        "description": help_text,
                        "inputSchema": model.model_json_schema(),
                    }
                    for name, (model, help_text) in TOOLS.items()
                ]
            }
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments", {})
            if (
                not isinstance(name, str)
                or name not in TOOLS
                or not isinstance(args, dict)
                or set(params) - {"name", "arguments", "_meta"}
            ):
                return _error(ident, -32602, "Invalid tool or arguments")
            try:
                TOOLS[name][0].model_validate(args)
                # The bridge can bind the client even if the first reply is lost.
                if name == "get_view":
                    self.attached = True
                value = self.call(name, args)
                result = {"content": [{"type": "text", "text": _encode(value).decode("ascii")}]}
            except (OSError, ValueError, TypeError, http.client.HTTPException, HTTPException):
                result = {"content": [{"type": "text", "text": _ERROR}], "isError": True}
        else:
            return _error(ident, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": ident, "result": result}


def serve(reader, writer, call):
    """One UTF-8 JSON-RPC message per line. Nothing else goes to stdout."""
    session = Session(call)
    try:
        while raw := reader.readline(_REQUEST + 1):
            if len(raw) > _REQUEST:
                while raw and not raw.endswith(b"\n"):
                    raw = reader.readline(_REQUEST + 1)
                response = _error(None, -32600, "Request too large")
            else:
                try:
                    response = session.request(_decode(raw))
                except (ValueError, TypeError, RecursionError, OverflowError):
                    response = _error(None, -32700, "Invalid message")
            if response is not None:
                writer.write(_encode(response) + b"\n")
                writer.flush()
    finally:
        if session.attached:
            try:
                call("disconnect", {})
            except (OSError, ValueError, TypeError, http.client.HTTPException, HTTPException):
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    token = os.getenv("ARCHSCOPE_MCP_TOKEN", "")
    if not 1 <= args.port <= 65535 or not _TOKEN.fullmatch(token):
        parser.error("Set ARCHSCOPE_MCP_TOKEN and the local ArchScope port.")
    try:
        serve(sys.stdin.buffer, sys.stdout.buffer, Loopback(args.port, token))
    except (BrokenPipeError, KeyboardInterrupt):
        return


if __name__ == "__main__":
    main()
