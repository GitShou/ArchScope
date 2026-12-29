"""One active job per project. Never persist request bodies or raw inputs."""

import hashlib
import json
import logging
import secrets
import sqlite3
import sys
from collections import OrderedDict
from contextlib import ExitStack
from contextvars import ContextVar
from pathlib import Path
from threading import Thread
from time import monotonic

from fastapi import HTTPException

from .cloud import Options
from .input_files import EXCLUDED_DIRS, MAX_FILE_BYTES, OMISSIONS, analysis_file
from .job_journal import MAX_EVENTS, Journal, stage_name

current: ContextVar = ContextVar("archscope_job", default=None)
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_SYNTAX_BYTES = 16 * 1024 * 1024
logger = logging.getLogger(__name__)
_covered = ContextVar("archscope_cache_covered", default=False)


def observe_input_candidate(base: Path, candidate: Path) -> None:
    # A new local import or a longer S3 suffix can change the resolved graph,
    # even if that candidate does not yet exist when we populate the cache.
    if _covered.get() and any(
        part.lower() in EXCLUDED_DIRS for part in candidate.relative_to(base).parts[:-1]
    ):
        _covered.set(False)


def fingerprint(
    base: Path, settings: dict, preview: bool, *, templates: list[str] | None = None
) -> bytes | None:
    # A file can become inaccessible between walking and reading. Let the
    # analyzer report the omission, without reading or populating the cache.
    try:
        return _fingerprint(base, settings, preview, templates)
    except InterruptedError:
        raise
    except OSError:
        return None


def _fingerprint(base: Path, settings: dict, preview: bool, templates: list[str] | None):
    # The CLI accepts explicitly configured templates regardless of extension.
    # Match them during the normal walk so a missing/excluded file, symlink or
    # out-of-scope path can never supply a cache hit or be read by this shortcut.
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
        dirs[:] = [d for d in dirs if d.lower() not in EXCLUDED_DIRS]
        if any((directory / d).is_symlink() or (directory / d).is_junction() for d in dirs):
            return None
        for name in names:
            f = directory / name
            if f not in required and name != OMISSIONS and not analysis_file(f):
                continue
            if f.is_symlink() or not f.is_file() or f.stat().st_size > MAX_FILE_BYTES:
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


def register(app, start, *, journal: Journal, analysis_lock, inventory) -> None:
    facts: OrderedDict = OrderedDict()
    cache: OrderedDict = OrderedDict()
    syntax: OrderedDict = OrderedDict()
    entries: dict = {}
    for prior in reversed(journal.history()):
        if prior.status == "running":
            # Owned by a worker in another process.
            continue
        state = {**prior.public(), "restored": True}
        retry = None
        if prior.status == "cancelled":
            if prior.mode and prior.registration and not prior.run:
                retry = Options(mode=prior.mode)
            state["resumable"] = retry is not None
        entries[prior.job] = (state, retry, None, prior.registration)

    def sizes():
        return {
            "graphs": len(cache),
            "bytes": sum(n for _, n in cache.copy().values()),
            "limit_bytes": MAX_CACHE_BYTES,
            "files": len(facts) + len(syntax),
            "syntax_bytes": sum(map(len, syntax.copy().values())),
            "syntax_limit_bytes": MAX_SYNTAX_BYTES,
            "inventories": len(inventory),
        }

    @app.get("/api/cache")
    def cache_info():
        return sizes()

    @app.delete("/api/cache")
    def clear_cache():
        if not analysis_lock.acquire(blocking=False):
            raise HTTPException(409, "解析の終了後に削除してください")
        try:
            cache.clear()
            facts.clear()
            syntax.clear()
            inventory.clear()
            return sizes()
        finally:
            analysis_lock.release()

    @app.get("/api/jobs/log")
    def log():
        events = []
        for event in journal.history():
            item = event.public()
            entry = entries.get(event.job)
            if event.status == "running" and entry and entry[2]:
                # The journal is written only on start and finish. Never expose
                # the live action name in a downloadable diagnostics report.
                item["stage"] = stage_name(entry[2].stage)
            events.append(item)
        return {"events": events}

    @app.post("/api/jobs", status_code=202)
    def submit(options: Options | None = None):
        return enqueue(options or Options())

    def enqueue(opts, expected_registration=None):
        work, progress, release = start(opts)
        progress.facts = facts
        progress.syntax = syntax
        progress.syntax_seen = set()
        key = secrets.token_hex(12)
        state = {"job": key, "status": "running", "reused": 0, "analysed": 0}
        retry = None
        if progress.resumable:
            # Never carry saved AI/AWS switches into a retry. CFn values may
            # be sensitive and remain available only in this process.
            retry = Options(mode=opts.mode, cfn_inputs=opts.cfn_inputs)
        started = monotonic()
        held = ExitStack()
        try:
            held.enter_context(journal.lease())
            first = journal.start(
                key,
                retry.mode
                if retry and not retry.cfn_inputs and retry.mode in ("local", "offline")
                else None,
                resumable=retry is not None,
                expected_registration=expected_registration,
            )
        except BaseException as exc:
            held.close()
            release()
            if isinstance(exc, (OSError, sqlite3.Error)):
                raise HTTPException(503, "ジョブ記録を保存できませんでした") from exc
            raise
        entries[key] = (state, retry, progress, first.registration)
        if len(entries) > MAX_EVENTS:
            entries.pop(next(iter(entries)))

        def event_for(result):
            return first.model_copy(
                update={
                    **{
                        k: state[k]
                        for k in ("analysed", "reused", "iac_hits", "file_hits")
                        if k in state
                    },
                    **result,
                    "stage": stage_name(progress.stage),
                    "duration_ms": round((monotonic() - started) * 1000),
                }
            )

        def persist(conn, run, cancelled):
            # Saving a run and completing its job are one transaction.
            journal.update(
                conn,
                event_for(
                    {"status": "cancelled" if cancelled else "completed", "run": run, "mode": None}
                ),
            )

        progress.persist = persist

        def worker():
            token = current.set((state, cache, progress))
            final = {}
            try:
                result = work()
                if result.get("cancelled"):
                    final.update(status="cancelled", resumable=False, run=result["id"])
                else:
                    final.update(status="completed", run=result["id"])
            except InterruptedError:
                final.update(status="cancelled", resumable=progress.resumable)
            except HTTPException as exc:
                final.update(status="failed", code=f"HTTP_{exc.status_code}", message=exc.detail)
            except sqlite3.Error:
                final.update(
                    status="failed",
                    code="DATABASE_ERROR",
                    message="データベースの空き容量と使用状況を確認してから再実行してください",
                )
            except Exception:  # noqa: BLE001 - worker boundary, redact provider and parser errors
                final.update(
                    status="failed", code="JOB_FAILED", message="解析を完了できませんでした"
                )
            finally:
                current.reset(token)
                event = event_for({k: final[k] for k in ("status", "run", "code") if k in final})
                try:
                    if "run" not in final:
                        journal.finish(event)
                except (sqlite3.Error, HTTPException):
                    final.update(
                        status="failed",
                        code="DATABASE_ERROR",
                        message="ジョブ記録を保存できませんでした",
                    )
                    event = event_for({"status": "failed", "code": "DATABASE_ERROR"})
                finally:
                    # Drop any callbacks carrying the request or project context.
                    progress.syntax_seen.clear()
                    progress.persist = None
                    progress.check_selection = None
                    held.close()
                    state.update(final)
                    release()
                logger.log(
                    logging.WARNING if state["status"] == "failed" else logging.INFO,
                    json.dumps(event.public(), ensure_ascii=False),
                )

        try:
            Thread(target=worker, daemon=True).start()
        except RuntimeError:
            try:
                journal.finish(event_for({"status": "failed", "code": "JOB_FAILED"}))
            finally:
                held.close()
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
        entry = entries.get(key)
        if entry is None:
            raise HTTPException(404)
        state, _, progress, registration = entry
        result = state.copy()
        if result["status"] == "running":
            result.update(progress.snapshot(True))
        elif result.get("resumable"):
            result["resumable"] = journal.matches_registration(registration)
        return result

    @app.post("/api/jobs/{key}/cancel")
    def cancel(key: str):
        # Never let a late click in another tab cancel the next run.
        entry = entries.get(key)
        if entry is None:
            raise HTTPException(404)
        state, _, progress, _ = entry
        if state["status"] == "running":
            progress.cancel.set()
        return inspect(key)

    @app.post("/api/jobs/{key}/resume", status_code=202)
    def resume(key: str):
        entry = entries.get(key)
        if entry is None or entry[0]["status"] != "cancelled":
            raise HTTPException(409, "中断済みのジョブを選択してください")
        state, opts, _, registration = entry
        if not state.get("resumable") or not opts or not registration:
            raise HTTPException(409, "実行条件を確認して再実行してください")
        # Recheck inside the journal transaction, even if the UI saw a match.
        return enqueue(opts, expected_registration=registration)
