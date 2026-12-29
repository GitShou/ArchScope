"""One active job per project. Never persist request bodies or raw inputs."""

import json
import logging
import secrets
import sqlite3
from contextlib import ExitStack
from threading import Thread
from time import monotonic

from fastapi import HTTPException

from .analysis_cache import AnalysisCache
from .cloud import Options
from .job_journal import MAX_EVENTS, Journal, stage_name

logger = logging.getLogger(__name__)


def register(app, start, *, journal: Journal, analysis_lock, inventory) -> None:
    cache = AnalysisCache()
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
        return {**cache.sizes(), "inventories": len(inventory)}

    @app.get("/api/cache")
    def cache_info():
        return sizes()

    @app.delete("/api/cache")
    def clear_cache():
        if not analysis_lock.acquire(blocking=False):
            raise HTTPException(409, "解析の終了後に削除してください")
        try:
            cache.clear()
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
        key = secrets.token_hex(12)
        state: dict[str, str | int | bool] = {"job": key, "status": "running"}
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
                    **progress.counts,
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
            final: dict[str, str | int | bool] = {}
            try:
                with cache.activate(progress.check, progress.counts):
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
                    progress.persist = None
                    progress.check_selection = None
                    held.close()
                    state.update(progress.counts)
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
            result.update(progress.counts)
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
