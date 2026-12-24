"""Versioned diagram edits for a registered project, independent of analysis history."""

import json
import sqlite3
from contextlib import closing
from typing import Annotated, Literal

from fastapi import HTTPException, Query
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def identifier(value: str) -> str:
    if value in {"__proto__", "prototype", "constructor"}:
        raise ValueError
    return value


Id = Annotated[str, Field(min_length=1, max_length=1024), AfterValidator(identifier)]
Repository = Annotated[str, Field(pattern=r"^([a-zA-Z][a-zA-Z0-9_-]{0,59})?$")]
Mode = Annotated[int, Field(ge=0, le=10)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Point(Model):
    x: float
    y: float


class Edge(Model):
    a: Id
    b: Id
    label: Literal["手動"]

    @model_validator(mode="after")
    def distinct(self):
        if self.a == self.b:
            raise ValueError
        return self


class Group(Model):
    id: str = Field(pattern=r"^group-[a-f0-9-]+$", max_length=1024)
    name: str = Field(min_length=1, max_length=40)
    members: list[Id] = Field(max_length=20000)
    closed: bool


Pins = dict[Id, Point]
ExternalId = Annotated[str, Field(pattern=r"^manual-[a-f0-9-]+$", max_length=1024)]


class Edit(Model):
    pins: Pins
    levels: dict[Literal["1", "2", "3"], Pins] = Field(default_factory=dict)
    external: dict[ExternalId, Annotated[str, Field(min_length=1, max_length=60)]] = Field(
        default_factory=dict
    )
    hidden: list[Id] = Field(max_length=20000)
    muted: list[Annotated[str, Field(min_length=1, max_length=8192)]] = Field(max_length=20000)
    added: list[Edge] = Field(max_length=20000)
    groups: list[Group] = Field(default_factory=list, max_length=20000)


class Update(Model):
    version: int = Field(ge=1, le=1)
    view_key: str
    mode: Mode
    repository: Repository
    instances: bool
    revision: int = Field(ge=0, lt=2**53)
    edit: Edit


def register(app, db, scope, view_key, begin_write):
    with closing(sqlite3.connect(db)) as c, c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS layouts(scope TEXT,mode INTEGER,repository TEXT,"
            "instances INTEGER,revision INTEGER,content TEXT,"
            "PRIMARY KEY(scope,mode,repository,instances))"
        )

    def decode(raw):
        try:
            value = json.loads(raw)
            if value["version"] != 1 or type(value["version"]) is not int:
                raise ValueError
            return Edit.model_validate(value["edit"])
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409, "保存済みの図の形式を確認してください") from exc

    @app.get("/api/edits")
    def read(mode: Annotated[Mode, Query()], repository: Repository = "", instances: bool = False):
        with closing(sqlite3.connect(db)) as c:
            row = c.execute(
                "SELECT revision,content FROM layouts "
                "WHERE scope=? AND mode=? AND repository=? AND instances=?",
                (scope, mode, repository, instances),
            ).fetchone()
        return {
            "version": 1,
            "view_key": view_key,
            "revision": row[0] if row else 0,
            "edit": decode(row[1]) if row else None,
        }

    @app.put("/api/edits")
    def write(body: Update):
        if body.view_key != view_key:
            raise HTTPException(409, "プロジェクトが変更されました。再読み込みしてください")
        content = '{"version":1,"edit":' + body.edit.model_dump_json() + "}"
        if len(content.encode("utf-16-le")) > 4_000_000:
            raise HTTPException(413, "編集データが大きすぎます")
        key = (scope, body.mode, body.repository, body.instances)
        with closing(sqlite3.connect(db)) as c, c:
            begin_write(c)
            if body.revision == 0:
                result = c.execute(
                    "INSERT OR IGNORE INTO layouts VALUES(?,?,?,?,1,?)", (*key, content)
                )
            else:
                result = c.execute(
                    "UPDATE layouts SET revision=revision+1,content=? "
                    "WHERE scope=? AND mode=? AND repository=? AND instances=? AND revision=?",
                    (content, *key, body.revision),
                )
            if result.rowcount != 1:
                raise HTTPException(409, "別の画面で編集されています。再読み込みしてください")
        return {"revision": body.revision + 1}
