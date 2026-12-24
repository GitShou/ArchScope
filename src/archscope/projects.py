"""Web project catalog. Data is scoped to the startup workspace and deployment."""

import errno
import hashlib
import json
import os
import sqlite3
import subprocess
import zipfile
from contextlib import closing
from pathlib import Path
from threading import Lock

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import git_source
from .cloud import Options
from .providers import available

EXCLUDED = {".git", ".aws", ".codex", ".venv", "node_modules"}


def excluded(path: Path) -> bool:
    return any(part.lower() in EXCLUDED for part in path.parts)


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,59}$")
    path: str = ""
    url: str = ""
    gitlab: bool = False
    branch: str = "main"
    commit: str = ""


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,59}$")
    repositories: list[Source] = Field(min_length=1, max_length=30)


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
        self.company = env == "company"
        self.external = allow_external
        self.picker = Lock()
        self.db = db
        self.base = base.resolve(strict=True)
        prefix = "picker:" if allow_external else ""
        self.key = hashlib.sha256((prefix + env + str(self.base)).encode()).hexdigest()
        self.remote = db.parent / "sources" / self.key
        self.lock = Lock()
        with closing(sqlite3.connect(db)) as c, c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS projects(workspace TEXT,name TEXT,content TEXT,PRIMARY KEY(workspace,name))"
            )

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

    def rows(self):
        with closing(sqlite3.connect(self.db)) as c:
            return {
                k: json.loads(v)
                for k, v in c.execute(
                    "SELECT name,content FROM projects WHERE workspace=? ORDER BY name", (self.key,)
                )
            }

    def resolve(self, items):
        paths = {}
        for item in items:
            base = self.remote if item["url"] else self.base
            rel = Path(item["location"])
            absolute = rel.is_absolute()
            if (
                (rel.anchor and not absolute)
                or (absolute and (item["url"] or rel == rel.parent))
                or str(rel).startswith("\\\\")
                or ".." in rel.parts
                or excluded(rel)
            ):
                raise ValueError
            path = (base / rel).resolve(strict=True)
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

    def save(self, project):
        if not self.lock.acquire(False):
            raise HTTPException(409, "取得中です")
        try:
            old = self.rows().get(project.id)
            if old is not None and not {i["id"] for i in old} <= {
                i.id for i in project.repositories
            }:
                raise HTTPException(409, "再読込して既存のリポジトリを含めてください")
            if len({r.id for r in project.repositories}) != len(project.repositories):
                raise ValueError
            items = []
            for r in project.repositories:
                if bool(r.path) == bool(r.url):
                    raise ValueError
                item = r.model_dump()
                if r.url:
                    if (
                        self.company
                        and not r.gitlab
                        and not r.url.startswith("https://github.com/")
                    ):
                        raise HTTPException(
                            422,
                            "公開GitHub用の指定です。社内GitLabの場合は「Git の接続先」で「社内 GitLab」を選択してください。選択欄がない場合はArchScopeを再起動し画面を再読み込みしてください",
                        )
                    if r.gitlab and not self.company:
                        raise HTTPException(422, "社内GitLabは会社モードで利用できます")
                    try:
                        path, sha = git_source.sync(
                            self.remote, r.url, r.branch, r.commit, gitlab=r.gitlab
                        )
                    except git_source.InvalidGitLab as exc:
                        raise HTTPException(
                            422,
                            "社内GitLabのHTTPSクローンURLと許可された接続先を確認してください。認証情報はURLに含めません",
                        ) from exc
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
                        if not r.gitlab:
                            raise
                        raise HTTPException(
                            422,
                            "GitLabの取得に失敗しました。VPN・証明書・Git Credential Managerの認証・URL・ブランチを確認してください",
                        ) from exc
                    item.update(location=path.relative_to(self.remote).as_posix(), revision=sha)
                else:
                    if r.gitlab:
                        raise ValueError
                    path = r.path
                    if path.startswith('"') and path.endswith('"'):
                        path = path[1:-1]
                    if not path.strip():
                        raise HTTPException(422, "ローカルフォルダーを指定してください")
                    item.update(path=path, location=path)
                items.append(item)
            self.resolve(items)
            with closing(sqlite3.connect(self.db)) as c, c:
                c.execute(
                    "INSERT OR REPLACE INTO projects VALUES(?,?,?)",
                    (self.key, project.id, json.dumps(items)),
                )
            return old is None
        except git_source.InvalidCommit as exc:
            raise HTTPException(
                422,
                "指定ブランチの履歴にある完全なコミットIDを入力してください（SHA-1は40桁、SHA-256は64桁）",
            ) from exc
        except (ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
            raise HTTPException(
                422, "パスの範囲・重複、GitのURL、ブランチ、コミットを確認してください"
            ) from exc
        finally:
            self.lock.release()


def preferences(app, db, scope, env):
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("CREATE TABLE IF NOT EXISTS preferences(scope TEXT PRIMARY KEY,content TEXT)")

    def read():
        with closing(sqlite3.connect(db)) as c:
            row = c.execute("SELECT content FROM preferences WHERE scope=?", (scope,)).fetchone()
            return json.loads(row[0]) if row else {}

    @app.put("/api/preferences")
    def save(opts: Options):
        if opts.provider and opts.provider not in available(env):
            raise HTTPException(422, "接続先を確認してください")
        if opts.bedrock_endpoint:
            from .bedrock import endpoint

            try:
                endpoint(opts.bedrock_endpoint, opts.bedrock_region)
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
        if env == "company":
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
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("INSERT OR REPLACE INTO preferences VALUES(?,?)", (scope, json.dumps(data)))
        return {"saved": True}

    return read
