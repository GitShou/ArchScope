"""A bounded, project-local job journal. Never persist requests, paths, or raw errors."""

import hashlib
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_EVENTS = 20


def stage_name(value: str) -> str:
    # Provider IDs and action labels are deliberately reduced to fixed phases.
    if value in {"静的解析", "履歴保存", "調査計画・評価", "待機中"}:
        return value
    if value.startswith("AWS ") or " AWS " in value:
        return "AWS 構成取得"
    return "AI 解析"


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1, le=1)
    job: str = Field(pattern=r"^[0-9a-f]{24}$")
    stamp: str = Field(pattern=r"^[0-9T:+.\-]{19,40}$")
    status: Literal["running", "completed", "failed", "cancelled"]
    code: str | None = Field(
        default=None, pattern=r"^(HTTP_[45][0-9]{2}|JOB_FAILED|DATABASE_ERROR|SERVER_RESTART)$"
    )
    stage: Literal["静的解析", "履歴保存", "調査計画・評価", "待機中", "AWS 構成取得", "AI 解析"]
    duration_ms: int = Field(default=0, ge=0)
    analysed: int = Field(default=0, ge=0)
    reused: int = Field(default=0, ge=0)
    file_hits: int = Field(default=0, ge=0)
    iac_hits: int = Field(default=0, ge=0)
    run: int | None = Field(default=None, gt=0)
    mode: Literal["local", "offline"] | None = None
    registration: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    def public(self) -> dict:
        return self.model_dump(exclude_none=True, exclude={"version", "registration", "mode"})


class Journal:
    def __init__(self, db: Path, scope: str, begin_write, registration):
        self.db = db
        self.scope = scope
        self.begin_write = begin_write
        self.registration = registration
        with closing(sqlite3.connect(db)) as c, c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS analysis_jobs(scope TEXT,job TEXT,event TEXT,PRIMARY KEY(scope,job))"
            )
        self.recover()

    @contextmanager
    def lease(self):
        # An OS lock is released on process exit. A second server opening the
        # same database must not turn a live worker into a resumable job.
        suffix = hashlib.sha256(self.scope.encode()).hexdigest()
        path = self.db.with_name(f".{self.db.name}.{suffix}.job")
        try:
            stream = path.open("a+b")
        except OSError as exc:
            raise HTTPException(503, "ジョブの保存先を確認してください") from exc
        with stream:
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise HTTPException(409, "このプロジェクトは別のプロセスで解析中です") from exc
            yield

    def _events(self, conn) -> list[Event]:
        events = []
        rows = conn.execute(
            "SELECT job,event FROM analysis_jobs WHERE scope=? ORDER BY rowid DESC LIMIT ?",
            (self.scope, MAX_EVENTS),
        )
        for job, raw in rows:
            try:
                event = Event.model_validate_json(raw)
            except (TypeError, ValidationError):
                continue
            if event.job == job:
                events.append(event)
        return events

    def recover(self):
        with closing(sqlite3.connect(self.db)) as c, c:
            if not any(item.status == "running" for item in self._events(c)):
                return
            try:
                with self.lease():
                    self.begin_write(c)
                    for item in self._events(c):
                        if item.status == "running":
                            self.update(
                                c,
                                item.model_copy(
                                    update={"status": "cancelled", "code": "SERVER_RESTART"}
                                ),
                            )
                    c.commit()
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise

    def start(
        self,
        key: str,
        mode: Literal["local", "offline"] | None,
        *,
        resumable: bool,
        expected_registration: str | None,
    ) -> Event:
        with closing(sqlite3.connect(self.db)) as c, c:
            self.begin_write(c)
            registration = self.registration(c) if resumable else None
            if expected_registration is not None and expected_registration != registration:
                raise HTTPException(409, "プロジェクトの変更後は再解析してください")
            event = Event(
                version=1,
                job=key,
                stamp=datetime.now(UTC).isoformat(),
                status="running",
                stage="静的解析",
                mode=mode,
                registration=registration,
            )
            c.execute(
                "INSERT INTO analysis_jobs VALUES(?,?,?)",
                (self.scope, key, event.model_dump_json()),
            )
            c.execute(
                "DELETE FROM analysis_jobs WHERE rowid IN (SELECT rowid FROM analysis_jobs WHERE scope=? ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
                (self.scope, MAX_EVENTS),
            )
            return event

    def update(self, c, event):
        c.execute(
            "UPDATE analysis_jobs SET event=? WHERE scope=? AND job=?",
            (event.model_dump_json(), self.scope, event.job),
        )

    def finish(self, event: Event):
        with closing(sqlite3.connect(self.db)) as c, c:
            self.begin_write(c)
            self.update(c, event)

    def history(self) -> list[Event]:
        with closing(sqlite3.connect(self.db)) as c:
            return self._events(c)

    def matches_registration(self, registration: str) -> bool:
        with closing(sqlite3.connect(self.db)) as c:
            return registration == self.registration(c)
