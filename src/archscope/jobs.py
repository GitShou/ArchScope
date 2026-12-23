"""One active job per project. Never persist request bodies or raw inputs."""

import hashlib
import json
import secrets
from collections import OrderedDict
from contextvars import ContextVar
from copy import deepcopy
from threading import Thread

from fastapi import HTTPException

from .cloud import Options

current: ContextVar = ContextVar("archscope_job", default=None)


def fingerprint(base, settings, preview):
    stamp = hashlib.sha256(json.dumps([str(base), settings, preview], sort_keys=True).encode())
    files = []
    for directory, dirs, names in base.walk(on_error=raise_io):
        dirs[:] = [
            d
            for d in dirs
            if d
            not in {
                ".git",
                ".venv",
                "node_modules",
                ".terraform",
                "diagram-output",
                "__pycache__",
                ".aws",
            }
        ]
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
                and name != "Dockerfile"
            ):
                continue
            if f.is_symlink() or not f.is_file() or f.stat().st_size > 4194304:
                return None
            files.append(f)
    for file in sorted(files):
        stamp.update(json.dumps(file.relative_to(base).as_posix()).encode())
        with file.open("rb") as stream:
            stamp.update(hashlib.file_digest(stream, "sha256").digest())
    return stamp.digest()


def raise_io(error):
    raise error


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
        return deepcopy(cache[key])
    result = fn()
    if (
        key
        and not result["metadata"].get("partial")
        and fingerprint(base, settings, preview) == key
    ):
        cache[key] = deepcopy(result)
        if len(cache) > 32:
            cache.popitem(last=False)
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
            try:
                result = work()
                state.update(status="completed", run=result["id"])
            except InterruptedError:
                state.update(
                    status="cancelled", resumable=not opts.ai and opts.mode in ("local", "offline")
                )
            except HTTPException as exc:
                state.update(status="failed", message=exc.detail)
            except Exception:  # noqa: BLE001 - worker boundary, redact provider and parser errors
                state.update(status="failed", message="解析を完了できませんでした")
            finally:
                current.reset(token)
                release()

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
