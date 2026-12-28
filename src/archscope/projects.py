"""Web project catalog. Data is scoped to the startup workspace and deployment."""

import errno
import hashlib
import json
import os
import sqlite3
import subprocess
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Lock

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import data_paths, git_source, migration, project_scope
from .cloud import Options
from .connections import ACCOUNT, REGION, bedrock_endpoint, provider_name, valid_profile

EXCLUDED = {".git", ".aws", ".codex", ".venv", "node_modules"}


def excluded(path: Path) -> bool:
    return any(part.lower() in EXCLUDED for part in path.parts)


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,59}$")
    path: str = ""
    url: str = ""
    gitlab: bool = Field(default=False, strict=True)
    github_private: bool = Field(default=False, strict=True)
    branch: str = "main"
    commit: str = ""


class AwsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    enabled: bool = False
    account: str = Field(default="", pattern=rf"^(?:{ACCOUNT})?$")
    region: str = Field(default="", pattern=rf"^(?:{REGION})?$", max_length=64)
    profile: str = ""

    @model_validator(mode="after")
    def complete(self):
        if self.enabled and not (self.account and self.region and self.profile):
            raise ValueError
        if self.profile and not valid_profile(self.profile):
            raise ValueError
        return self

    @classmethod
    def from_saved(cls, data):
        return cls(
            enabled=data.get("verify_on_run", False),
            account=data.get("account", ""),
            profile=data.get("profile") or "",
            region=data.get("region", ""),
        )


class Name(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,59}$")


class Project(Name):
    aws: AwsSettings | None = None
    repositories: list[Source] = Field(min_length=1, max_length=30)


class SaveProject(Project):
    revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    create_only: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def enforce_revision(self):
        # Old clients sent neither create_only nor a revision.
        if (
            "create_only" in self.model_fields_set and not self.create_only and not self.revision
        ) or (self.create_only and self.revision):
            raise ValueError
        return self


class Transfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, le=1, strict=True)
    project: Project


def settings_revision(scope, data):
    return hashlib.sha256(json.dumps([scope, data], sort_keys=True).encode()).hexdigest()


def read_settings(c, scope):
    row = c.execute("SELECT content FROM preferences WHERE scope=?", (scope,)).fetchone()
    return json.loads(row[0]) if row else {}


def store_settings(c, scope, data):
    c.execute("INSERT OR REPLACE INTO preferences VALUES(?,?)", (scope, json.dumps(data)))


def choose_folder():
    """Open the native folder picker on the local Windows desktop."""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$dialog = New-Object Windows.Forms.FolderBrowserDialog
$dialog.Description = 'ArchScope - Select repository'
$dialog.ShowNewFolderButton = $false
$owner = New-Object Windows.Forms.Form
$owner.TopMost = $true
try {
    if ($dialog.ShowDialog($owner) -eq 'OK') {
        [Console]::Write($dialog.SelectedPath)
    }
} finally {
    $dialog.Dispose()
    $owner.Dispose()
}
"""
    return subprocess.run(
        [str(shell), "-NoProfile", "-STA", "-NonInteractive", "-Command", script],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


class Catalog:
    def __init__(self, db, base, env, *, allow_external=False) -> None:
        self.company = env in {"company", "unified"}
        self.external = allow_external
        self.picker = Lock()
        self.db = db
        self.base = base.resolve(strict=True)
        identity = data_paths.workspace_identity(db, self.base, allow_external=allow_external)
        self.key = project_scope.workspace_key(identity, env, allow_external=allow_external)
        self.origins = (
            {
                project_scope.workspace_key(identity, mode, allow_external=allow_external): mode
                for mode in ("company", "personal")
            }
            if env == "unified"
            else {}
        )
        self.remote = db.parent / "sources" / self.key
        self.lock = Lock()
        with closing(sqlite3.connect(db)) as c, c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS projects(workspace TEXT,name TEXT,content TEXT,PRIMARY KEY(workspace,name))"
            )

            c.execute(
                "CREATE TABLE IF NOT EXISTS project_epochs("
                "workspace TEXT,name TEXT,generation INTEGER,PRIMARY KEY(workspace,name))"
            )
            c.execute("CREATE TABLE IF NOT EXISTS preferences(scope TEXT PRIMARY KEY,content TEXT)")
        if self.origins:
            migration.initialize(db, self.key, self.origins)

    def _storage(self, c, name):
        return migration.lookup(c, self.key, name, self.origins)

    def scope(self, c, name):
        return self._storage(c, name).scope(c)

    def analysis_id(self, c, name):
        """A display alias must not change IDs referenced by earlier edits."""
        return self._storage(c, name).name

    def budget_scope(self, name):
        with closing(sqlite3.connect(self.db)) as c:
            return self._storage(c, name).budget

    def migration_report(self):
        return migration.report(self.db, self.key, self.origins) if self.origins else None

    def _visible(self, items):
        # Unified settings can add GitLab to a previously personal registration.
        return self.company or not any(i.get("gitlab") for i in items)

    def active(self, name, scope):
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("BEGIN")
            storage = self._storage(c, name)
            row = c.execute(
                "SELECT content FROM projects WHERE workspace=? AND name=?",
                (storage.workspace, storage.name),
            ).fetchone()
            return bool(
                row
                and storage.scope(c) == scope
                and (self.company or self._visible(json.loads(row[0])))
            )

    def sources(self, name, scope):
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("BEGIN")
            if scope != self.scope(c, name):
                raise HTTPException(409, "プロジェクトが変更されました。再起動してください")
            return self.record(c, name)

    @staticmethod
    def revision(scope, items, data):
        raw = json.dumps([scope, items, data], sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()

    def record(self, c, name, expected=None):
        storage = self._storage(c, name)
        row = c.execute(
            "SELECT content FROM projects WHERE workspace=? AND name=?",
            (storage.workspace, storage.name),
        ).fetchone()
        if not row:
            raise HTTPException(404, "プロジェクトが見つかりません")
        items = json.loads(row[0])
        if not self._visible(items):
            raise HTTPException(404, "プロジェクトが見つかりません")
        if expected is not None:
            scope = self.scope(c, name)
            if expected != self.revision(scope, items, read_settings(c, scope)):
                raise HTTPException(409, "登録内容が変更されました。一覧を再読み込みしてください")
        return items

    @contextmanager
    def changing(self):
        if not self.lock.acquire(False):
            raise HTTPException(409, "プロジェクトの更新中です")
        try:
            yield
        finally:
            self.lock.release()

    def pick(self):
        if not self.picker.acquire(False):
            raise HTTPException(409, "フォルダー選択画面が既に開いています")
        try:
            selected = choose_folder()
            if not selected:
                return {"path": ""}
            path = Path(selected).resolve(strict=True)
            if not path.is_dir() or path == path.parent or excluded(path):
                raise HTTPException(422, "リポジトリのフォルダーを選択してください")
            if data_paths.overlaps_package(path):
                raise HTTPException(422, "配布フォルダーを含まない解析対象を選択してください")
            if path.is_relative_to(self.base):
                return {"path": str(path.relative_to(self.base))}
            if not self.external:
                raise HTTPException(422, "指定した作業フォルダー内から選択してください")
            return {"path": str(path)}
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(
                422, "フォルダー選択に失敗しました。パスを直接入力してください"
            ) from exc
        finally:
            self.picker.release()

    def _records(self, c):
        for name, raw in migration.records(c, self.key, self.origins):
            items = json.loads(raw)
            if self._visible(items):
                yield name, items

    def rows(self):
        with closing(sqlite3.connect(self.db)) as c:
            return dict(self._records(c))

    def local_path(self, raw, *, remote=False):
        rel = Path(raw)
        absolute = rel.is_absolute()
        if (
            (rel.anchor and not absolute)
            or (absolute and (remote or rel == rel.parent))
            or str(raw).replace("/", "\\").startswith("\\\\")
            or ".." in rel.parts
            or excluded(rel)
            or '"' in raw
            or (absolute and not self.external and not rel.is_relative_to(self.base))
        ):
            raise ValueError
        return rel

    def resolve(self, items, *, project=None):
        paths = {}
        remote = self.remote
        if project is not None and self.origins:
            with closing(sqlite3.connect(self.db)) as c:
                remote = self.db.parent / "sources" / self._storage(c, project).cache
        for item in items:
            base = remote if item["url"] else self.base
            rel = self.local_path(item["location"], remote=bool(item["url"]))
            absolute = rel.is_absolute()
            path = (base / rel).resolve(strict=True)
            if not item["url"] and data_paths.overlaps_package(path):
                raise HTTPException(422, "配布フォルダーを含まない解析対象を選択してください")
            if (
                not path.is_dir()
                or path == path.parent
                or (absolute and path != rel)
                or (not path.is_relative_to(base) and not (absolute and self.external))
                or excluded(path)
                or any(p.is_relative_to(path) or path.is_relative_to(p) for p in paths.values())
            ):
                raise ValueError
            paths[item["id"]] = path
        return paths

    def validate_source(self, r: Source, *, listing: bool = False) -> None:
        if bool(r.path) == bool(r.url):
            raise ValueError
        if r.url:
            try:
                git_source.validate_project_remote(
                    r.url, company=self.company, gitlab=r.gitlab, github_private=r.github_private
                )
            except git_source.GitLabNotSelected as exc:
                raise HTTPException(
                    422,
                    "Git の接続先を確認してください。社内GitLabの場合は「社内 GitLab」を選択してください",
                ) from exc
            except git_source.GitLabUnavailable as exc:
                raise HTTPException(422, "社内GitLabは会社モードで利用できます") from exc
        else:
            if (
                r.gitlab
                or r.github_private
                or r.commit
                or (r.branch != "main" and not listing)
                or not r.path.strip('"').strip()
                or any(ord(ch) < 32 for ch in r.path)
                or "://" in r.path
            ):
                raise ValueError
            self.local_path(
                r.path[1:-1] if r.path.startswith('"') and r.path.endswith('"') else r.path
            )
        git_source.validate_ref(r.branch, r.commit, listing=listing)

    def validate_project(self, project):
        if len({r.id for r in project.repositories}) != len(project.repositories):
            raise ValueError
        for r in project.repositories:
            self.validate_source(r)

    def revisions(self, source: Source):
        try:
            self.validate_source(source, listing=True)
            local = None
            if not source.url:
                item = {"id": source.id, "location": source.path.strip('"'), "url": ""}
                local = self.resolve([item])[source.id]
            return git_source.revisions(
                source.url,
                source.branch,
                gitlab=source.gitlab,
                github_private=source.github_private,
                local=local,
            )
        except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
            raise HTTPException(
                422, "Gitの一覧を取得できません。接続先・認証・パス・ブランチを確認してください"
            ) from exc

    def save(self, project):
        with self.changing():
            return self.update(project)

    def _check_reservation(self, c, storage):
        if not self.origins and migration.reserved(c, storage):
            raise HTTPException(409, "このIDは統合先で使用済みです。別のIDを指定してください")

    def update(self, project):
        try:
            with closing(sqlite3.connect(self.db)) as c:
                c.execute("BEGIN")
                storage = self._storage(c, project.id)
                self._check_reservation(c, storage)
                scope = storage.scope(c)
                remote = self.db.parent / "sources" / storage.cache
                exists = c.execute(
                    "SELECT 1 FROM projects WHERE workspace=? AND name=?",
                    (storage.workspace, storage.name),
                ).fetchone()
                expected = getattr(project, "revision", None)
                if not exists and expected is not None:
                    raise HTTPException(
                        409, "削除済みのプロジェクトです。一覧を再読み込みしてください"
                    )
                old = self.record(c, project.id, expected) if exists else None
            if old is not None and getattr(project, "create_only", False):
                raise HTTPException(409, "同じプロジェクトIDが登録されています")
            if old is not None and not {i["id"] for i in old} <= {
                i.id for i in project.repositories
            }:
                raise HTTPException(409, "再読込して既存のリポジトリを含めてください")
            self.validate_project(project)
            self.resolve(
                [
                    {"id": r.id, "location": r.path.strip('"'), "url": ""}
                    for r in project.repositories
                    if r.path
                ]
            )
            items = []
            for r in project.repositories:
                item = r.model_dump()
                if r.url:
                    try:
                        path, sha = git_source.sync(
                            remote,
                            r.url,
                            r.branch,
                            r.commit,
                            gitlab=r.gitlab,
                            github_private=r.github_private,
                        )
                    except OSError as exc:
                        code = getattr(exc, "winerror", None)
                        if code == 206 or exc.errno == errno.ENAMETOOLONG:
                            detail = (
                                "Gitの保存先のパスが長すぎます。履歴DBを短いパスに指定してください"
                            )
                        elif code == 267 or isinstance(exc, NotADirectoryError):
                            detail = "Gitの作業フォルダーを開けません。保存先とパスの長さを確認してください"
                        elif isinstance(exc, FileNotFoundError):
                            detail = "Gitの実行ファイルと作業フォルダーを確認してください"
                        else:
                            detail = "Gitの実行権限と保存先の書き込み権限を確認してください"
                        raise HTTPException(422, detail) from exc
                    except subprocess.SubprocessError as exc:
                        if not r.gitlab and not r.github_private:
                            raise
                        service = "GitLab" if r.gitlab else "非公開GitHub"
                        raise HTTPException(
                            422,
                            service
                            + "の取得に失敗しました。VPN・証明書・Git Credential Managerの認証・URL・ブランチを確認してください",
                        ) from exc
                    item.update(location=path.relative_to(remote).as_posix(), revision=sha)
                else:
                    path = r.path
                    if path.startswith('"') and path.endswith('"'):
                        path = path[1:-1]
                    if not path.strip():
                        raise HTTPException(422, "ローカルフォルダーを指定してください")
                    item.update(path=path, location=path)
                items.append(item)
            self.resolve(items, project=project.id)
            with closing(sqlite3.connect(self.db)) as c, c:
                c.execute("BEGIN IMMEDIATE")
                self._check_reservation(c, storage)
                current = c.execute(
                    "SELECT content FROM projects WHERE workspace=? AND name=?",
                    (storage.workspace, storage.name),
                ).fetchone()
                if (
                    scope != self.scope(c, project.id)
                    or (json.loads(current[0]) if current else None) != old
                ):
                    raise HTTPException(409, "登録内容が変更されました。再読み込みしてください")
                if expected is not None:
                    self.record(c, project.id, expected)
                if project.aws is not None:
                    data = read_settings(c, scope)
                    data.update(
                        project.aws.model_dump(exclude={"enabled"}),
                        verify_on_run=project.aws.enabled,
                    )
                    store_settings(c, scope, data)
                c.execute(
                    "INSERT OR REPLACE INTO projects VALUES(?,?,?)",
                    (storage.workspace, storage.name, json.dumps(items)),
                )
                if self.origins and old is None:
                    migration.bind(c, self.key, project.id, storage, storage.cache)
            return old is None
        except git_source.InvalidGitLab as exc:
            raise HTTPException(
                422,
                "社内GitLabのHTTPSクローンURLと許可された接続先を確認してください。認証情報はURLに含めません",
            ) from exc
        except git_source.InvalidCommit as exc:
            raise HTTPException(
                422,
                "指定ブランチの履歴にある完全なコミットIDを入力してください（SHA-1は40桁、SHA-256は64桁）",
            ) from exc
        except (ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
            raise HTTPException(
                422, "パスの範囲・重複、GitのURL、ブランチ、コミットを確認してください"
            ) from exc

    def overview(self):
        result = []
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("BEGIN")
            for name, items in self._records(c):
                scope = self.scope(c, name)
                data = read_settings(c, scope)
                latest = c.execute(
                    "SELECT stamp,count,partial FROM runs WHERE scope=? ORDER BY id DESC LIMIT 1",
                    (scope,),
                ).fetchone()
                count = c.execute("SELECT COUNT(*) FROM runs WHERE scope=?", (scope,)).fetchone()[0]
                result.append(
                    {
                        "id": name,
                        **(
                            {"project_uid": project_scope.project_uid(scope)}
                            if self.origins
                            else {}
                        ),
                        "revision": self.revision(scope, items, data),
                        "repositories": [
                            {p: v for p, v in item.items() if p != "location"} for item in items
                        ],
                        "aws": {
                            "enabled": data.get("verify_on_run", False),
                            "account": data.get("account", ""),
                            "region": data.get("region", ""),
                            "profile": data.get("profile") or "",
                        },
                        "summary": {
                            "runs": count,
                            "latest": {
                                "stamp": latest[0],
                                "count": latest[1],
                                "partial": bool(latest[2]),
                            }
                            if latest
                            else None,
                        },
                    }
                )
        return result

    def preview(self, body: Transfer):
        try:
            self.validate_project(body.project)
        except ValueError as exc:
            raise HTTPException(422, "移行先のパス・Git設定を確認してください") from exc
        return body

    def export(self, name: str, revision: str):
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("BEGIN")
            items = self.record(c, name, revision)
            data = read_settings(c, self.scope(c, name))
        try:
            sources = [
                Source(**{k: v for k, v in item.items() if k in Source.model_fields})
                for item in items
            ]
            project = Project(id=name, repositories=sources, aws=AwsSettings.from_saved(data))
            return self.preview(Transfer(version=1, project=project))
        except ValueError as exc:
            raise HTTPException(
                422, "移行前にプロジェクトのAWS・Git設定を確認してください"
            ) from exc

    def duplicate(self, name, new, revision):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            items = self.record(c, name, revision)
            storage = self._storage(c, new)
            self._check_reservation(c, storage)
            try:
                c.execute(
                    "INSERT INTO projects VALUES(?,?,?)",
                    (storage.workspace, storage.name, json.dumps(items)),
                )
                if self.origins:
                    migration.bind(c, self.key, new, storage, self._storage(c, name).cache)
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "同じプロジェクトIDが登録されています") from exc
            store_settings(c, self.scope(c, new), read_settings(c, self.scope(c, name)))

    def delete(self, name, expected, revision):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            self.record(c, name, revision)
            storage = self._storage(c, name)
            scope = storage.scope(c)
            if expected != scope:
                raise HTTPException(409, "プロジェクトが変更されました。再起動してください")
            # Existing databases may not have opened a diagram yet.
            for table in ("diagram_actions", "diagrams", "analysis_jobs"):
                if c.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone():
                    c.execute(f"DELETE FROM {table} WHERE scope=?", (scope,))
            for table in ("runs", "annotations", "reviews", "layouts", "preferences"):
                c.execute(f"DELETE FROM {table} WHERE scope=?", (scope,))
            c.execute(
                "DELETE FROM projects WHERE workspace=? AND name=?",
                (storage.workspace, storage.name),
            )
            c.execute(
                "INSERT INTO project_epochs VALUES(?,?,1) ON CONFLICT(workspace,name) "
                "DO UPDATE SET generation=generation+1",
                (storage.workspace, storage.name),
            )


def register(app, catalog, build, launcher):
    mounted = {}

    def mount(key):
        previous = mounted.get(key)
        if previous:
            previous.state.removed = True
            app.router.routes[:] = [
                r for r in app.routes if getattr(r, "app", None) is not previous
            ]
        child = build(key)
        app.mount("/p/" + key, child)
        mounted[key] = child

    for key in catalog.rows():
        mount(key)

    @app.get("/api/projects")
    def projects():
        return {
            "workspace": str(catalog.base) if launcher else catalog.base.name,
            "launcher": launcher,
            "gitlab": catalog.company,
            "picker": launcher and os.name == "nt",
            "projects": catalog.overview(),
            **({"migration": catalog.migration_report()} if catalog.origins else {}),
        }

    @app.post("/api/projects")
    def save_project(project: SaveProject):
        with catalog.changing():
            created = catalog.update(project)
            if created or project.id not in mounted:
                mount(project.id)
        return {"id": project.id}

    app.post("/api/projects/git")(catalog.revisions)
    app.post("/api/projects/preview")(catalog.preview)
    app.get("/api/projects/{name}/export")(catalog.export)

    @app.post("/api/projects/{name}/duplicate")
    def duplicate(name: str, target: Name, revision: str):
        with catalog.changing():
            catalog.duplicate(name, target.id, revision)
            mount(target.id)
        return {"id": target.id}

    @app.delete("/api/projects/{name}")
    def remove(name: str, revision: str):
        with catalog.changing():
            child = mounted.get(name)
            if not child:
                raise HTTPException(404, "プロジェクトが見つかりません")
            state = child.state
            with state.gate:
                if state.active or state.analysis.locked():
                    raise HTTPException(409, "処理中です。終了後に削除してください")
                catalog.delete(name, state.scope, revision)
                state.removed = True
            app.router.routes[:] = [r for r in app.routes if getattr(r, "app", None) is not child]
            del mounted[name]
        return {"id": name}


def preference_values(opts: Options, env: str) -> dict:
    """Validate and allowlist user settings before opening the write transaction."""
    profiles = (opts.profile, opts.bedrock_profile, *(t.profile for t in opts.additional))
    if any(profile and not valid_profile(profile) for profile in profiles):
        raise HTTPException(422, "AWS プロファイル名を確認してください。認証情報は保存できません")
    try:
        provider_name(opts.provider, env)
    except ValueError as exc:
        raise HTTPException(422, "接続先を確認してください") from exc
    if opts.bedrock_endpoint:
        try:
            bedrock_endpoint(opts.bedrock_endpoint, opts.bedrock_region)
        except ValueError as exc:
            raise HTTPException(422, "BedrockのURLを確認してください") from exc
    fields = {
        "provider",
        "account",
        "profile",
        "region",
        "limit",
        "ai_timeout",
        "codex_model",
        "openai_model",
        "input_rate",
        "output_rate",
        "budget_usd",
        "monthly_usd",
        "cache_minutes",
        "rounds",
    }
    fields.update({"ai_enabled", "mcp_enabled"})
    if env in ("company", "unified"):
        fields.update(
            {
                "bedrock_model",
                "bedrock_count_tokens",
                "bedrock_profile",
                "bedrock_region",
                "bedrock_endpoint",
                "haiku",
                "sonnet",
                "opus",
                "auto_model",
            }
        )
    data = opts.model_dump(include=fields, exclude_none=True)
    data["additional"] = [
        t.model_dump(include={"profile", "region", "account"}, exclude_none=True)
        for t in opts.additional
    ]
    if opts.ai_enabled:
        if not opts.provider:
            raise HTTPException(422, "有効にする AI の接続方法を指定してください")
        # Validate the exact normal-run payload, without one-off instructions or overrides.
        Options.model_validate({**data, "ai": True, "mode": "local"}).check(env)
    return data


def active_aws(scope: str, data: dict) -> dict | None:
    """Only a registered, explicitly enabled primary target is eligible."""
    if (
        not scope.startswith(project_scope.REGISTERED_PREFIX)
        or data.get("verify_on_run") is not True
    ):
        return None
    try:
        primary = AwsSettings.from_saved(data)
        limits = Options.model_validate(
            {k: data[k] for k in ("limit", "cache_minutes") if k in data}
        )
    except ValueError:
        return None
    return {
        **primary.model_dump(exclude={"enabled"}),
        "limit": limits.limit,
        "cache_minutes": limits.cache_minutes,
    }


def saved_run(scope: str, values: dict, request: Options, env: str):
    """Resolve exactly the values shown in this tab, without inheriting per-run overrides."""
    allowed = {"use_saved", "settings_revision", "cfn_inputs"}
    if request.verify_on_run is True:
        allowed.update({"verify_on_run", "preview_digest"})
    if request.model_fields_set - allowed:
        raise HTTPException(422, "保存済み設定と個別の実行条件は併用できません")
    if request.settings_revision != settings_revision(scope, values):
        raise HTTPException(409, "設定が変更されました。画面を更新してください")
    target = {}
    if request.verify_on_run:
        active = active_aws(scope, values)
        if not active:
            raise HTTPException(409, "照合先が無効です。設定を確認してください")
        target = {**active, "mode": "verify", "preview_digest": request.preview_digest}
    # An older UI never displayed a verification destination. Do not upgrade
    # a legacy use_saved request to a live acquisition.
    inputs = {**target, "cfn_inputs": request.cfn_inputs}
    base = Options.model_validate(inputs)
    if values.get("ai_enabled") is not True:
        return base, None, False
    # A defective AI configuration must not change the AWS destination or
    # trigger provider discovery. Keep only persistent model parameters.
    try:
        fields = {
            "provider",
            "ai_timeout",
            "codex_model",
            "openai_model",
            "input_rate",
            "output_rate",
            "budget_usd",
            "monthly_usd",
            "bedrock_profile",
            "bedrock_region",
            "bedrock_endpoint",
            "bedrock_model",
            "bedrock_count_tokens",
            "auto_model",
            "haiku",
            "sonnet",
            "opus",
        }
        provider = {k: values[k] for k in fields if k in values}
        if not provider.get("provider"):
            raise ValueError("provider")
        opts = Options.model_validate({**inputs, **provider, "ai": True})
        return opts, opts.check(env), False
    except (ValueError, HTTPException):
        return base, None, True


def preferences(app, db, scope, env, begin_write, *, on_disable=None):
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("CREATE TABLE IF NOT EXISTS preferences(scope TEXT PRIMARY KEY,content TEXT)")

    def read():
        with closing(sqlite3.connect(db)) as c:
            return read_settings(c, scope)

    @app.put("/api/preferences")
    def save(opts: Options, revision: str | None = None):
        data = preference_values(opts, env)
        with closing(sqlite3.connect(db)) as c, c:
            begin_write(c)
            current = read_settings(c, scope)
            if revision is not None and revision != settings_revision(scope, current):
                raise HTTPException(409, "設定が更新されています。設定画面を開き直してください")
            if opts.verify_on_run is not None:
                data["verify_on_run"] = opts.verify_on_run
            elif "verify_on_run" in current:
                data["verify_on_run"] = current["verify_on_run"]
                for field in ("account", "profile", "region"):
                    if field not in opts.model_fields_set and field in current:
                        data[field] = current[field]
            if scope.startswith(project_scope.REGISTERED_PREFIX):
                try:
                    AwsSettings.from_saved(data)
                except ValueError as exc:
                    raise HTTPException(
                        422, "AWSアカウント・リージョン・プロファイル名を確認してください"
                    ) from exc
            store_settings(c, scope, data)
        if on_disable and not data.get("mcp_enabled"):
            on_disable()
        return {
            "saved": True,
            "settings_revision": settings_revision(scope, data),
            "active_aws": active_aws(scope, data),
        }

    return read
