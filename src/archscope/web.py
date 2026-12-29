"""Loopback-only workspace for explicit local and cloud analysis."""

import argparse
import asyncio
import os
import secrets
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock
from typing import Literal

import uvicorn
import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import data_paths, diagram_store, history, layout_store, project_scope, projects
from .adapters import ANALYSIS_ERRORS
from .analysis import analyze_project, analyze_single
from .aws import ERRORS
from .aws import compare as compare_inventory
from .bedrock_check import explain, https_check
from .cloud import Options, execute, preview
from .connections import (
    ENVIRONMENTS,
    MAX_API_CALLS,
    available,
    bedrock_defaults,
    environment,
    valid_profile,
)
from .discover import lost_template
from .frontend import ensure_ui
from .graph_facts import facts
from .investigate import Progress
from .limits import Ledger, monthly_limit
from .projects import Catalog, preferences
from .reconciliation import read_inputs, record_coverage
from .stack_inputs import (
    PreviewKey,
    Rematch,
    StackBatch,
    StackPage,
    StackPreviews,
    StackRequest,
    batch_inputs,
    match_inputs,
    stack_inputs,
    stack_page,
)
from .workspace import NoAnalysisTargets


class Review(BaseModel):
    decision: Literal["approved", "rejected", "pending"]


class Annotation(BaseModel):
    node: str
    label: str = Field(max_length=80)
    note: str = Field(max_length=1000)


def compare(before, after):
    if any(g["metadata"].get("partial") for g in (before, after)):
        raise HTTPException(409, "部分解析を含むため比較できません")
    if lost_template(before["metadata"], after["metadata"]) or lost_template(
        after["metadata"], before["metadata"]
    ):
        raise HTTPException(409, "以前の構成ファイルを認識できません。形式と解析範囲を確認してください")
    left, right = facts(before), facts(after)
    return [
        {
            "key": k,
            "status": "added" if k not in left else "removed" if k not in right else "changed",
            "before": left.get(k),
            "after": right.get(k),
        }
        for k in sorted(left.keys() | right.keys())
        if left.get(k) != right.get(k)
    ]


def direct_history_scope(db: Path, original: str) -> str:
    """Reuse a sole personal archive. Keep both keys distinct on a collision."""
    if not db.is_file():
        return original
    personal = "personal:" + original
    with closing(sqlite3.connect(db)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        keys = {
            row[0]
            for table in ("runs", "preferences", "monthly", "reviews", "annotations")
            if table in tables
            for row in conn.execute(
                f"SELECT DISTINCT scope FROM {table} WHERE scope IN (?,?)", (original, personal)
            )
        }
    return personal if keys == {personal} else original


def create_app(
    repo: Path,
    config: Path | None,
    db: Path,
    port: int,
    dist: Path,
    snapshot: Path | None = None,
    mapping: Path | None = None,
    deployment: str | None = None,
    *,
    workspace_root: Path | None = None,
    project_id=None,
    catalog=None,
    parent_token=None,
    bridge=None,
    launcher=False,
    allow_external=False,
):
    from . import diagram_mcp, profile_check

    env = environment(deployment)
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    host = f"127.0.0.1:{port}"
    token = parent_token or secrets.token_hex(32)
    lock = Lock()
    progress = Progress()

    @app.get("/api/progress")
    def status():
        return progress.snapshot(lock.locked())

    @app.post("/api/cancel")
    def cancel():
        # Compatibility for callers without a job ID. Browser jobs use their own key.
        target = progress
        active = lock.locked()
        if active:
            target.cancel.set()
        return target.snapshot(active)

    db.parent.mkdir(parents=True, exist_ok=True)
    if project_id:
        budget_scope = catalog.budget_scope(project_id)
        with closing(sqlite3.connect(db)) as conn:
            scope = catalog.scope(conn, project_id)
            analysis_id = catalog.analysis_id(conn, project_id)
        app.state.gate = Lock()
        app.state.analysis = lock
        app.state.scope = scope
        app.state.active = 0
        app.state.removed = False
    else:
        scope = project_scope.direct(repo, config, snapshot, mapping, env)
        if env == "unified" and not launcher:
            scope = direct_history_scope(db, scope)
        budget_scope = scope
    view_key = project_scope.view_key(scope)
    if not launcher:
        from . import design_export

        design_export.register(app, db, scope, view_key)

    def begin_write(conn):
        # Another server may have deleted the registration while this request was running.
        conn.execute("BEGIN IMMEDIATE")
        if project_id and catalog.scope(conn, project_id) != scope:
            raise HTTPException(409, "登録が変更されたため保存できません。再起動してください")

    if project_id:
        layout_store.register(app, db, scope, view_key, begin_write)
        diagram_store.register(app, db, scope, view_key, begin_write, bridge=bridge)
        if bridge is not None:
            diagram_mcp.register(
                app,
                bridge=bridge,
                db=db,
                scope=scope,
                view_key=view_key,
                active=lambda: catalog.active(project_id, scope),
            )
    saved = preferences(
        app,
        db,
        scope,
        env,
        begin_write,
        on_disable=(lambda: bridge.disable(view_key)) if project_id and bridge else None,
    )
    ledger = Ledger(db, budget_scope)
    inventory_cache: dict = {}
    if not project_id:
        bridge = diagram_mcp.register(app)
        catalog = Catalog(db, workspace_root or repo, env, allow_external=allow_external)

        if launcher and os.name == "nt":

            @app.post("/api/projects/folder")
            async def pick_folder(request: Request):
                # A refresh, tab close or abort must release the desktop dialog.
                cancel = Event()

                async def watch_disconnect():
                    while (await request.receive())["type"] != "http.disconnect":
                        pass
                    cancel.set()

                watcher = asyncio.create_task(watch_disconnect())
                try:
                    return await asyncio.to_thread(catalog.pick, cancel)
                finally:
                    cancel.set()
                    watcher.cancel()
                    await asyncio.gather(watcher, return_exceptions=True)

        def build_child(key):
            return create_app(
                repo,
                None,
                db,
                port,
                dist,
                deployment=env,
                project_id=key,
                catalog=catalog,
                parent_token=token,
                bridge=bridge,
            )

        projects.register(app, catalog, build_child, launcher)

    def analyze_inputs(opts):
        data, sources = static_inputs(opts)
        if opts.ai and opts.review_relations:
            from .assist import with_review

            data = with_review(data, sources)
        if opts.investigation:
            from .investigation_plan import expand_candidates

            expand_candidates(data, sources, opts.review_relations)
        data.pop("_source_bindings", None)
        return data, sources

    def static_inputs(opts):
        cfn = {key: item.model_dump(exclude_unset=True) for key, item in opts.cfn_inputs.items()}
        if not project_id:
            paths = {}
            graph = analyze_project(repo, config, preview=opts.ai, cfn_inputs=cfn, source_map=paths)
            return graph, paths or repo
        from .workspace import workspace

        items = catalog.sources(project_id, scope)
        paths = catalog.resolve(items, project=project_id)
        settings = {
            "cfn_inputs": cfn,
            "project": analysis_id,
            "repositories": [{"id": k, "path": k} for k in paths],
        }
        graph = workspace(repo, settings, analyze_single, opts.ai, registered=paths)
        graph["metadata"]["revisions"] = {
            i["id"]: i["revision"] for i in items if i.get("revision")
        }
        # Keep the same paths for relation review and follow-up investigation,
        # even if another tab updates this project while analysis is running.
        return graph, paths

    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,scope TEXT,stamp TEXT,count INTEGER,partial INTEGER,data TEXT)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS annotations(scope TEXT,node TEXT,kind TEXT,label TEXT,note TEXT,PRIMARY KEY(scope,node,kind))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS reviews(scope TEXT,digest TEXT,decision TEXT,PRIMARY KEY(scope,digest))"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS runs_scope ON runs(scope,id)")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if (
            request.headers.get("host") != host
            or request.headers.get("origin", f"http://{host}") != f"http://{host}"
        ):
            return Response(status_code=403)
        if "/api/" in request.url.path and request.headers.get("x-archscope") != token:
            return Response(status_code=403)
        if project_id:
            if not await run_in_threadpool(catalog.active, project_id, scope):
                return JSONResponse(
                    {"detail": "登録が変更されました。再起動してください"}, status_code=409
                )
            with app.state.gate:
                previous = request.headers.get("x-archscope-view")
                if app.state.removed or (previous and previous != view_key):
                    return JSONResponse(
                        {"detail": "プロジェクトが変更されました。再読み込みしてください"},
                        status_code=409,
                    )
                app.state.active += 1
            try:
                res = await call_next(request)
            finally:
                with app.state.gate:
                    app.state.active -= 1
        else:
            res = await call_next(request)
        res.headers["Cache-Control"] = "no-store"
        res.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'",
        )
        return res

    @app.get("/")
    def home():
        return HTMLResponse(f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="project-view" content="{view_key}"><meta name="session" content="{token}"><title>ArchScope</title><link href="/app.css" rel="stylesheet">
<div id="root" data-launcher="{int(launcher)}"></div><script src="/app.js"></script></html>""")

    if not project_id:

        @app.get("/guide.html", include_in_schema=False)
        def user_guide() -> FileResponse:
            # Only the standalone guide's embedded script is allowed on this page.
            guide = dist / "ArchScope-Guide.html"
            if not guide.is_file() or guide.is_symlink() or guide.stat().st_size == 0:
                raise HTTPException(404, "操作ガイドがありません。配布ファイルまたはビルド結果を確認してください。")
            return FileResponse(
                guide,
                media_type="text/html",
                headers={
                    "Content-Security-Policy": (
                        "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
                        "script-src 'sha256-90mIt69FMnZzM6h64TS4jaiY9bHdbXe5uklKgrZymXQ='; "
                        "connect-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                    ),
                    "Referrer-Policy": "no-referrer",
                    "X-Content-Type-Options": "nosniff",
                },
            )

    @app.get("/favicon.ico")
    def favicon():
        return Response(status_code=204)

    @app.get("/app.js")
    def script():
        return FileResponse(dist / "app.js", media_type="application/javascript")

    @app.get("/app.css")
    def styles():
        return FileResponse(dist / "app.css", media_type="text/css")

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        if request.url.path.endswith("/api/edits") or any(
            part in request.url.path for part in ("/api/diagrams/", "/api/diagram-actions/")
        ):
            return JSONResponse({"detail": "図の編集データを確認してください"}, status_code=422)
        if request.url.path.startswith("/api/projects/"):
            return JSONResponse(
                {"detail": "設定の形式・バージョンとIDを確認してください"}, status_code=422
            )
        if "/cfn/" in request.url.path:
            return JSONResponse(
                {"detail": "AWS接続先とスタック名の形式を確認してください"},
                status_code=422,
            )
        if request.url.path == "/api/projects":
            field = exc.errors()[0]["loc"]
            if "aws" in field:
                detail = "AWSアカウント（12桁）・リージョン・プロファイル名を確認してください"
            elif field[-1] == "id":
                label = "リポジトリID" if "repositories" in field else "プロジェクトID"
                detail = (
                    label + "は英字で始まる半角英数字・ハイフン・下線の60文字以内で入力してください"
                )
            else:
                detail = "プロジェクトの入力内容を確認してください。リポジトリは1〜30件です"
            return JSONResponse({"detail": detail}, status_code=422)
        return JSONResponse(
            {"detail": f"入力形式を確認してください。AWSの呼び出し上限は1〜{MAX_API_CALLS}です。"},
            status_code=422,
        )

    profile_check.register(app)
    if launcher:
        return app

    @app.get("/api/runs")
    def runs():
        settings = saved()
        with closing(sqlite3.connect(db)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id,stamp,count,partial FROM runs WHERE scope=? ORDER BY id DESC", (scope,)
            )
            return {
                "view_key": view_key,
                "server_edits": bool(project_id),
                "mcp_enabled": bool(project_id and settings.get("mcp_enabled") is True),
                "settings_revision": projects.settings_revision(scope, settings),
                "active_aws": projects.active_aws(scope, settings),
                "active_provider": settings.get("provider", "")
                if settings.get("ai_enabled") and settings.get("provider") in available(env)
                else "",
                "repo": project_id or repo.name,
                "environment": env,
                "config": config.name if config else None,
                "runs": [dict(r) for r in rows],
            }

    @app.get("/api/defaults")
    def defaults():
        data = saved()
        bedrock = bedrock_defaults(env)
        return {
            "environment": env,
            "providers": available(env),
            "saved": data,
            "settings_revision": projects.settings_revision(scope, data),
            "month_total": ledger.update(0)[1],
            "endpoint": bedrock.endpoint or "",
            "region": bedrock.region or ("" if env == "unified" else "ap-northeast-1"),
            "model": bedrock.model or "",
            "snapshot": bool(snapshot),
        }

    @app.post("/api/bedrock-https")
    def bedrock_https(opts: Options):
        if "bedrock" not in available(env) or not opts.ai or opts.provider != "bedrock":
            raise HTTPException(422, "Bedrockを選択してください")
        try:
            return {
                "message": https_check(
                    opts.runtime_endpoint(env),
                    opts.bedrock_region,
                    opts.bedrock_profile,
                )
            }
        except ValueError as exc:
            raise HTTPException(
                422, "RuntimeのHTTPSエンドポイントとリージョンを確認してください"
            ) from exc
        except (*ERRORS, OSError) as exc:
            raise HTTPException(502, explain(exc, "HTTPS")) from exc

    @app.post("/api/provider-check")
    def probe(opts: Options):
        runtime = opts.check(env)
        if not runtime:
            raise HTTPException(422, "AIを有効にしてください")
        try:
            return {"provider": runtime.provider, "message": runtime.probe()}
        except (*ERRORS, OSError, ValueError, TypeError, KeyError) as exc:
            if runtime.provider == "bedrock":
                raise HTTPException(502, explain(exc, runtime.operation)) from exc
            from .codex_cli import LoginRequired, MissingCLI

            codex_error = "Codex CLI を実行できません。実行権限を確認してください"
            if isinstance(exc, (MissingCLI, FileNotFoundError)):
                codex_error = "Codex CLI が見つかりません。Codex デスクトップ版または CLI をインストールし、ArchScope を再起動してください"
            elif isinstance(exc, LoginRequired):
                codex_error = "Codex CLI で ChatGPT ログインを確認できません。ChatGPT アカウントでログインしてください"
            elif isinstance(exc, TimeoutError):
                codex_error = "Codex CLI のログイン確認がタイムアウトしました"
            detail = {
                "codex": codex_error,
                "openai": "OPENAI_API_KEY とモデル ID を確認してください",
            }
            raise HTTPException(
                502, detail.get(runtime.provider, "接続確認に失敗しました")
            ) from exc

    def resolve(request):
        if request.use_saved:
            return projects.saved_run(scope, saved(), request, env)
        return request, request.check(env), False

    def selection(request):
        if request.use_saved and request.verify_on_run:
            return catalog.sources(project_id, scope)
        return None

    @app.post("/api/preview")
    def inspect_inputs(opts: Options):
        request = opts
        opts, runtime, _ = resolve(request)
        registration = selection(request)
        try:
            data, _ = analyze_inputs(opts)
        except NoAnalysisTargets as exc:
            raise HTTPException(422, exc.user_message()) from exc
        except (ValueError, OSError, RecursionError, yaml.YAMLError, *ANALYSIS_ERRORS) as exc:
            raise HTTPException(422, "解析対象のファイルを確認してください") from exc
        return preview(data, opts, runtime, registration=registration)

    def start(opts):
        nonlocal progress
        request = opts
        opts, runtime, invalid_provider = resolve(request)
        registration = selection(request)
        if registration is not None and not opts.preview_digest:
            raise HTTPException(422, "AWS 照合前に対象と入力を再確認してください")

        def check_selection():
            if registration is not None and registration != selection(request):
                raise HTTPException(409, "対象リポジトリが変更されました。画面を更新してください")
            if request.settings_revision != projects.settings_revision(scope, saved()):
                raise HTTPException(409, "接続設定が変更されました。画面を更新してください")

        if runtime and runtime.metered:
            initial = saved().get("monthly_usd")

            def reservation_limit(conn):
                if project_id and catalog.scope(conn, project_id) != scope:
                    raise ValueError("registration changed")
                latest = projects.read_settings(conn, scope)
                if request.use_saved and request.settings_revision != projects.settings_revision(
                    scope, latest
                ):
                    raise ValueError("settings changed")
                return monthly_limit(opts.monthly_usd, initial, latest.get("monthly_usd"))

            runtime.monthly = (ledger, reservation_limit)
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "解析中です")
        progress = Progress()
        progress.stage = "静的解析"
        progress.inventory = inventory_cache
        if request.use_saved and (runtime or registration is not None):
            progress.check_selection = check_selection
        progress.resumable = (
            not opts.ai and opts.mode in ("local", "offline") and not invalid_provider
        )

        def work():
            try:
                data, source_base = analyze_inputs(opts)
                progress.check()
                if (
                    opts.preview_digest
                    and opts.preview_digest
                    != preview(data, opts, runtime, registration=registration)["preview_digest"]
                ):
                    raise HTTPException(
                        422, "確認後に解析対象が変わりました。再度プレビューしてください"
                    )
                local_snapshot = snapshot and mapping and opts.mode == "local"
                if local_snapshot:
                    ids, snap = read_inputs(data["nodes"], mapping, snapshot, {})
                if invalid_provider:
                    data["diagnostics"].append(
                        {
                            "severity": "warning",
                            "code": "AI_SETTINGS_INVALID",
                            "scope": "AI の設定が不完全なため未実行",
                        }
                    )
                    data["metadata"]["partial"] = True
                if request.use_saved and (runtime or registration is not None):
                    check_selection()
                if env == "unified" or registration is not None:
                    execute(data, opts, runtime, source_base, progress, keep_partial=True)
                else:
                    execute(data, opts, runtime, source_base, progress)
                if local_snapshot:
                    data["comparison"] = compare_inventory(data["nodes"], snap, ids)
                    record_coverage(data, snap, comparison=data["comparison"])
                cancelled = data.get("investigation", {}).get("reason") == "cancelled"
                if cancelled:
                    data["metadata"]["partial"] = True
                else:
                    progress.check()
            except InterruptedError:
                raise
            except NoAnalysisTargets as exc:
                raise HTTPException(422, exc.user_message()) from exc
            except (
                TypeError,
                ValueError,
                OSError,
                RecursionError,
                yaml.YAMLError,
                *ANALYSIS_ERRORS,
            ) as exc:
                raise HTTPException(422, "設定と解析対象のファイルを確認してください") from exc
            progress.stage = "履歴保存"
            encoded = history.encode(data)
            if not cancelled:
                progress.check()
            with closing(sqlite3.connect(db)) as conn, conn:
                begin_write(conn)
                cur = conn.execute(
                    "INSERT INTO runs(scope,stamp,count,partial,data) VALUES (?,?,?,?,?)",
                    (
                        scope,
                        datetime.now(UTC).isoformat(),
                        len(data["nodes"]),
                        bool(data["metadata"].get("partial")),
                        encoded,
                    ),
                )
                if not cancelled:
                    progress.check()
                if persist := getattr(progress, "persist", None):
                    persist(conn, cur.lastrowid, cancelled)
                return {"id": cur.lastrowid, **({"cancelled": True} if cancelled else {})}

        return work, progress, lock.release

    from .job_journal import Journal
    from .jobs import register

    def registration_id(conn):
        if not project_id:
            return view_key
        return catalog.revision(scope, catalog.record(conn, project_id), {})

    journal = Journal(db, scope, begin_write, registration_id)
    register(
        app,
        start,
        journal=journal,
        analysis_lock=lock,
        inventory=inventory_cache,
    )

    @app.post("/api/runs")
    def run(options: Options | None = None):
        work, _, release = start(options or Options())
        try:
            with journal.lease():
                return work()
        except InterruptedError as exc:
            raise HTTPException(409, "中断しました") from exc
        finally:
            release()

    def read_graph(run_id: int):
        return history.load(db, scope, run_id)

    @app.get("/api/runs/{run_id}")
    def read(run_id: int):
        return history.load(db, scope, run_id, details=True)

    def stack_limit(target):
        if env == "unified" and not valid_profile(target.profile):
            raise HTTPException(422, "AWS プロファイルを指定してください")
        return saved().get("limit", MAX_API_CALLS)

    @app.post("/api/cfn/stacks")
    async def list_stacks(target: StackPage, request: Request):
        return await profile_check.until_disconnect(
            request, lambda pending: stack_page(target, stack_limit(target), pending)
        )

    stack_previews = StackPreviews()

    def refresh_stack_templates(overrides):
        try:
            graph, _ = static_inputs(Options(cfn_inputs=overrides))
            return graph.get("cfn", {})
        except (ValueError, OSError, RecursionError, yaml.YAMLError, *ANALYSIS_ERRORS):
            # Keep the parent preview, but never guess a missing child binding.
            return {}

    @app.post("/api/runs/{run_id}/cfn/batch")
    async def import_stacks(run_id: int, target: StackBatch, request: Request):
        def fetch(pending):
            roots = read(run_id).get("cfn", {})
            return batch_inputs(
                target,
                roots,
                stack_limit(target),
                refresh_stack_templates,
                stack_previews,
                run_id,
                pending,
            )

        return await profile_check.until_disconnect(request, fetch)

    @app.post("/api/runs/{run_id}/cfn/rematch")
    def rematch_stacks(run_id: int, request: Rematch):
        preview = stack_previews.get(run_id, request.preview_id)
        roots = read(run_id).get("cfn", {})
        result = match_inputs(preview, roots, request.bindings, refresh_stack_templates)
        return {**result, "preview_id": request.preview_id}

    @app.post("/api/runs/{run_id}/cfn/discard")
    def discard_stacks(run_id: int, request: PreviewKey):
        stack_previews.discard(run_id, request.preview_id)
        return {"discarded": True}

    @app.post("/api/runs/{run_id}/cfn/inputs")
    async def import_stack(run_id: int, target: StackRequest, request: Request):
        def fetch(pending):
            root = read(run_id).get("cfn", {}).get(target.root)
            if not root:
                raise HTTPException(404, "対象テンプレートを選び直してください")
            return stack_inputs(target, root["fields"], stack_limit(target), pending)

        return await profile_check.until_disconnect(request, fetch)

    @app.put("/api/runs/{run_id}/review/{index}")
    def review(run_id: int, index: int, body: Review, include_graph: bool = False):
        items = read_graph(run_id).get("inferred", [])
        if not 0 <= index < len(items):
            raise HTTPException(404, "推定結果が見つかりません")
        digest = history.fingerprint(items[index])
        group = items[index].get("conflict")
        with closing(sqlite3.connect(db)) as conn, conn:
            begin_write(conn)
            # The group is always the one generated by the server. Replacing
            # its winner must be atomic even for concurrent review requests.
            if group and body.decision == "approved":
                conn.executemany(
                    "INSERT OR REPLACE INTO reviews VALUES (?,?,?)",
                    [
                        (scope, history.fingerprint(item), "rejected")
                        for i, item in enumerate(items)
                        if i != index and item.get("conflict") == group
                    ],
                )
            if body.decision == "pending":
                conn.execute("DELETE FROM reviews WHERE scope=? AND digest=?", (scope, digest))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO reviews VALUES (?,?,?)", (scope, digest, body.decision)
                )
        # Send the committed decisions, including all conflict peers, in one response.
        return read(run_id) if include_graph else body

    @app.put("/api/runs/{run_id}/annotation")
    def annotate(run_id: int, edit: Annotation):
        node = read_graph(run_id)["nodes"].get(edit.node)
        if not node:
            raise HTTPException(404, "対象が見つかりません")
        label, note = edit.label.strip(), edit.note.strip()
        with closing(sqlite3.connect(db)) as conn, conn:
            begin_write(conn)
            params = (scope, edit.node, node["type"])
            if label or note:
                conn.execute(
                    "INSERT OR REPLACE INTO annotations VALUES (?,?,?,?,?)", (*params, label, note)
                )
            else:
                conn.execute("DELETE FROM annotations WHERE scope=? AND node=? AND kind=?", params)
        return {"label": label, "note": note}

    @app.get("/api/diff/{old}/{new}")
    def diff(old: int, new: int):
        return compare(read_graph(old), read_graph(new))

    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--environment", choices=ENVIRONMENTS, help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path, default=data_paths.data_dir() / "history.sqlite")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    if bool(args.snapshot) != bool(args.mapping):
        parser.error("Use --snapshot and --mapping together")
    dist = Path(__file__).resolve().parent / "static"
    try:
        ensure_ui(dist)
    except (OSError, subprocess.CalledProcessError):
        parser.error("Web UI update failed. Run Setup.bat and check the npm build log.")
    if not all((dist / name).is_file() for name in ["app.js", "app.css"]):
        parser.error("Build frontend first")
    if not args.repo and (args.config or args.snapshot):
        parser.error("--config and --snapshot require --repo")
    if args.workspace and not args.workspace.is_dir():
        parser.error("Invalid workspace")
    repo = args.repo or args.workspace or data_paths.launcher_root()
    if not repo.is_dir() or not 1024 <= args.port <= 65535:
        parser.error("Invalid repository or port")
    try:
        environment(args.environment)
    except ValueError:
        parser.error("ARCHSCOPE_ENVIRONMENT conflicts with --environment")
    app = create_app(
        repo.resolve(),
        args.config.resolve() if args.config else None,
        args.db,
        args.port,
        dist,
        args.snapshot.resolve() if args.snapshot else None,
        args.mapping.resolve() if args.mapping else None,
        args.environment,
        workspace_root=args.workspace,
        launcher=args.repo is None,
        allow_external=args.repo is None and args.workspace is None,
    )

    class LocalServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started and args.open_browser:
                import webbrowser

                webbrowser.open(f"http://127.0.0.1:{args.port}/")

    LocalServer(uvicorn.Config(app, host="127.0.0.1", port=args.port, proxy_headers=False)).run()


if __name__ == "__main__":
    main()
