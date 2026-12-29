"""Bounded display projections and tables, independent of the renderer and HTTP."""

import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints, model_validator

from .diagram_model import View

Label = Annotated[
    str, StringConstraints(max_length=512, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]*$")
]
Id = Annotated[str, StringConstraints(pattern=r"^n[1-9][0-9]{0,5}$")]
Coordinate = Annotated[float, Field(ge=-1e7, le=1e7, allow_inf_nan=False)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Change(Record):
    instance: Label = ""
    key: Label
    design: Label
    actual: Label


class Node(Record):
    id: Id
    name: Label
    type: Label
    x: Coordinate
    y: Coordinate
    status: Label = ""
    changes: list[Change] = Field(default_factory=list, max_length=1000)


class Edge(Record):
    source: Id = Field(alias="from")
    to: Id
    label: Label
    conditional: bool
    inferred: bool

    @property
    def kind(self):
        flags = [
            label for b, label in [(self.conditional, "条件付き"), (self.inferred, "推定")] if b
        ]
        return "・".join(flags) or "検出"


class Drawing(Record):
    title: Label
    depth: int = Field(ge=1, le=4)
    nodes: list[Node] = Field(min_length=1, max_length=25000)
    edges: list[Edge] = Field(max_length=50000)
    saved: View | None = None

    @model_validator(mode="after")
    def linked(self):
        ids = {n.id for n in self.nodes}
        if len(ids) != len(self.nodes) or any(
            e.source not in ids or e.to not in ids for e in self.edges
        ):
            raise ValueError("invalid projection")
        return self

    @property
    def heading(self):
        positions = {n.id: (n.x, n.y) for n in self.nodes}
        caution = (
            "同位置の接続は明細を参照　"
            if any(positions[e.source] == positions[e.to] for e in self.edges)
            else ""
        )
        return caution + (
            f"{self.title}   /   Lv.{self.depth}   /   {len(self.nodes)} 件・{len(self.edges)} 接続"
        )


_policy = json.loads(Path(__file__).with_name("share_policy.json").read_text("utf-8"))
CATEGORIES = frozenset(_policy["categories"])
RELATIONS = frozenset(_policy["relations"])
_ACCOUNT_DIGITS = _policy["accountMask"]["minimumDigits"]
_UNMASKED_ACCOUNT = re.compile(rf"[0-9]{{{_ACCOUNT_DIGITS}}}")


def check_share(d: Drawing, level: str):
    if d.title not in {"構成図", "保存済み構成図"}:
        raise ValueError("shared title")
    for i, node in enumerate(d.nodes, 1):
        if node.id != f"n{i}" or node.changes or node.status:
            raise ValueError("shared metadata")
        if level == "team":
            if _UNMASKED_ACCOUNT.search(node.name) or _UNMASKED_ACCOUNT.search(node.type):
                raise ValueError("unmasked account")
        elif node.type not in CATEGORIES or node.name != (
            f"{node.type}-{i}" if level == "external" else node.type
        ):
            raise ValueError("shared name")
    for edge in d.edges:
        if (
            edge.label != "接続"
            if level == "public"
            else edge.label.removesuffix(" ?") not in RELATIONS
        ):
            raise ValueError("shared connection")


class Document(Record):
    _partial: bool = PrivateAttr(False)
    format: Literal["xlsx", "pptx", "docx", "pdf", "zip"]
    paper: Literal["A3", "A4"]
    level: Literal["local", "team", "external", "public"]
    diagrams: list[Drawing] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def limits(self):
        count = sum(
            len(d.nodes) + len(d.edges) + sum(len(n.changes) for n in d.nodes)
            for d in self.diagrams
        )
        if count > 75000 or (
            self.format != "xlsx"
            and (
                count > 4000 or any(len(d.nodes) > 250 or len(d.edges) > 750 for d in self.diagrams)
            )
        ):
            raise ValueError("split large views")
        if self.level != "local":
            for d in self.diagrams:
                check_share(d, self.level)
        return self

    @property
    def caption(self):
        return ("部分解析　/　" if self._partial else "") + {
            "local": "自分用",
            "team": "チーム",
            "external": "外部共有",
            "public": "公開",
        }[self.level]

    def tables(self) -> list[tuple[str, list[str], list[list[str]]]]:
        resources: list[list[str]] = []
        links: list[list[str]] = []
        changes: list[list[str]] = []
        for i, d in enumerate(self.diagrams, 1):
            prefix = [f"{i:02}  {d.title}"]
            by_id = {n.id: n.name for n in d.nodes}
            for n in d.nodes:
                resources.append(
                    [
                        *prefix,
                        n.id,
                        n.name,
                        n.type,
                        n.status or ("未照合" if self.level == "local" else "非収録"),
                    ]
                )
                changes.extend(
                    [*prefix, n.id, n.name, c.instance, c.key, c.design, c.actual]
                    for c in n.changes
                )
            links.extend(
                [*prefix, e.source, by_id[e.source], e.to, by_id[e.to], e.label, e.kind]
                for e in d.edges
            )
        return [
            ("リソース一覧", ["図", "ID", "表示名", "種別", "照合"], resources),
            (
                "通信要件一覧",
                ["図", "送信元ID", "起点", "宛先ID", "終点", "関係・操作", "根拠"],
                links,
            ),
            ("設定差分一覧", ["図", "ID", "表示名", "実体", "項目", "設計", "取得結果"], changes),
        ]


NOTE = (
    "表示範囲の記録です。関係には依存・参照も含まれます。通信の許可や到達性は別途確認してください。"
)
