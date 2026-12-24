"""One active job per project. Never persist request bodies or raw inputs."""

import hashlib
import json
import logging
import secrets
import sqlite3
import sys
from collections import OrderedDict
from contextvars import ContextVar
from pathlib import Path
from threading import Thread
from time import monotonic

from fastapi import HTTPException

from .cloud import Options

current: ContextVar = ContextVar("archscope_job", default=None)
MAX_CACHE_BYTES = 64 * 1024 * 1024
logger = logging.getLogger(__name__)
_EXCLUDED = {".git", ".venv", "node_modules", ".terraform", "diagram-output", "__pycache__", ".aws"}
_covered = ContextVar("archscope_cache_covered", default=False)


def observe_input_candidate(base: Path, candidate: Path) -> None:
    # A new local import or a longer S3 suffix can change the resolved graph,
    # even if that candidate does not yet exist when we populate the cache.
    if _covered.get() and any(
        part.lower() in _EXCLUDED for part in candidate.relative_to(base).parts[:-1]
    ):
        _covered.set(False)


def fingerprint(
    base: Path, settings: dict, preview: bool, *, templates: list[str] | None = None
) -> bytes | None:
    # The CLI accepts explicitly configured templates regardless of extension.
    # Match them during the normal walk so a missing/excluded file, symlink or
    # out-of-scope path can never supply a cache hit or be read by this shortcut.
    from .app_inventory import recognized

    roots = settings.get("roots", []) if isinstance(settings, dict) else None
    if not isinstance(roots, list):
        return None
    # The resolver reports nested templates and Terraform module directories only
    # after parsing. Never cache a graph unless the normal walk covered them all.
    uncovered = {base / path for path in templates or ()}
    required: set[Path] = set()
    directories: set[Path] = set()
    for root in roots:
        if not isinstance(root, dict) or not isinstance(root.get("path"), str):
            return None
        if root.get("kind") == "cfn":
            required.add(base / root["path"])
        elif root.get("kind") == "terraform":
            directories.add(base / root["path"])
    stamp = hashlib.sha256(json.dumps([str(base), settings, preview], sort_keys=True).encode())
    files = []
    for directory, dirs, names in base.walk(on_error=raise_io):
        directories.discard(directory)
        uncovered.discard(directory)
        dirs[:] = [d for d in dirs if d not in _EXCLUDED]
        if any((directory / d).is_symlink() or (directory / d).is_junction() for d in dirs):
            return None
        for name in names:
            f = directory / name
            if (
                f.suffix.lower()
                not in {
                    ".tf",
                    ".tfvars",
                    ".yaml",
                    ".yml",
                    ".json",
                    ".ts",
                    ".js",
                    ".py",
                    ".php",
                    ".toml",
                    ".ini",
                    ".sql",
                    ".ps1",
                    ".sh",
                }
                and not recognized(f)
                and f not in required
            ):
                continue
            if f.is_symlink() or not f.is_file() or f.stat().st_size > 4194304:
                return None
            files.append(f)
            required.discard(f)
            uncovered.discard(f)
    if required or directories or uncovered:
        return None
    for file in sorted(files):
        stamp.update(json.dumps(file.relative_to(base).as_posix()).encode())
        with file.open("rb") as stream:
            stamp.update(hashlib.file_digest(stream, "sha256").digest())
    return stamp.digest()


def raise_io(error):
    raise error


def _copy_graph(value):
    """Graphs are acyclic JSON trees. Share immutable leaves, never mutable containers."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return {key: _copy_graph(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_graph(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_copy_graph(item) for item in value)
    return value


def _graph_bytes(value) -> int:
    # Deliberately overestimate shared strings. Charged only on a cache miss.
    size = sys.getsizeof(value)
    if isinstance(value, str):
        return size
    if isinstance(value, dict):
        return size + sum(map(sys.getsizeof, value)) + sum(map(_graph_bytes, value.values()))
    if isinstance(value, (tuple, list)):
        return size + sum(map(_graph_bytes, value))
    return size


def analyse_cached(base, settings, preview, fn):
    ctx = current.get()
    if not ctx:
        return fn()
    job, cache, progress = ctx
    progress.check()
    key = fingerprint(base, settings, preview)
    progress.check()
    if key and key in cache:
        job["reused"] += 1
        cache.move_to_end(key)
        return _copy_graph(cache[key][0])
    token = _covered.set(True)
    try:
        result = fn()
        covered = _covered.get()
    finally:
        _covered.reset(token)
    if (
        key
        and covered
        and not result["metadata"].get("partial")
        and fingerprint(base, settings, preview, templates=result["metadata"].get("templates"))
        == key
    ):
        size = _graph_bytes(result)
        if size <= MAX_CACHE_BYTES:
            while len(cache) >= 32 or size + sum(n for _, n in cache.values()) > MAX_CACHE_BYTES:
                cache.popitem(last=False)
            cache[key] = _copy_graph(result), size
    job["analysed"] += 1
    progress.check()
    return result


def file_facts(key, compute):
    """Only cache extracted symbols or redacted facts. Rejoin dependencies each run."""
    ctx = current.get()
    if not ctx or not hasattr(ctx[2], "facts"):
        return compute()
    state, _, progress = ctx
    progress.check()
    cache = progress.facts
    if key in cache:
        state["file_hits"] = state.get("file_hits", 0) + 1
        cache.move_to_end(key)
        return cache[key]
    result = compute()
    if len(result) < 4096:
        cache[key] = result
        if len(cache) > 1024:
            cache.popitem(last=False)
    return result


def register(app, start, status) -> None:
    facts: OrderedDict = OrderedDict()
    cache: OrderedDict = OrderedDict()
    entries = {}

    @app.post("/api/jobs", status_code=202)
    def submit(options: Options | None = None):
        opts = options or Options()
        work, progress, release = start(opts)
        progress.facts = facts
        key = secrets.token_hex(12)
        state = {"job": key, "status": "running", "reused": 0, "analysed": 0}
        entries[key] = (state, opts)
        if len(entries) > 20:
            entries.pop(next(iter(entries)))

        def worker():
            token = current.set((state, cache, progress))
            started = monotonic()
            try:
                result = work()
                if result.get("cancelled"):
                    state.update(status="cancelled", resumable=False, run=result["id"])
                else:
                    state.update(status="completed", run=result["id"])
            except InterruptedError:
                state.update(
                    status="cancelled", resumable=not opts.ai and opts.mode in ("local", "offline")
                )
            except HTTPException as exc:
                state.update(status="failed", code=f"HTTP_{exc.status_code}", message=exc.detail)
            except sqlite3.Error:
                state.update(
                    status="failed",
                    code="DATABASE_ERROR",
                    message="データベースの空き容量と使用状況を確認してから再実行してください",
                )
            except Exception:  # noqa: BLE001 - worker boundary, redact provider and parser errors
                state.update(
                    status="failed", code="JOB_FAILED", message="解析を完了できませんでした"
                )
            finally:
                current.reset(token)
                release()
                # Only record controlled fields, never the input, error body or paths.
                event = {
                    k: state[k]
                    for k in ("job", "status", "code", "analysed", "reused")
                    if k in state
                }
                event["stage"] = progress.stage
                event["duration_ms"] = round((monotonic() - started) * 1000)
                logger.log(
                    logging.WARNING if state["status"] == "failed" else logging.INFO,
                    json.dumps(event, ensure_ascii=False),
                )

        try:
            Thread(target=worker, daemon=True).start()
        except RuntimeError:
            release()
            del entries[key]
            raise
        return {"job": key}

    @app.get("/api/jobs")
    def latest():
        if not entries:
            return {}
        return inspect(next(reversed(entries)))

    @app.get("/api/jobs/{key}")
    def inspect(key: str):
        if key not in entries:
            raise HTTPException(404)
        state = entries[key][0]
        return {**state, **(status() if state["status"] == "running" else {})}

    @app.post("/api/jobs/{key}/resume", status_code=202)
    def resume(key: str):
        if key not in entries or entries[key][0]["status"] != "cancelled":
            raise HTTPException(409, "中断済みのジョブを選択してください")
        opts = entries[key][1]
        if opts.ai or opts.mode in {"inventory", "verify"}:
            raise HTTPException(409, "外部接続は再プレビューしてください")
        return submit(opts)
