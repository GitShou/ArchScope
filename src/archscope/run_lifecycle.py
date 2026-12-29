"""Verify a request, execute it once, then atomically store the result and job receipt."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from . import history, projects
from .analysis_cache import CacheCounts
from .aws import compare
from .bedrock import Runtime
from .cloud import Options, preview
from .investigate import Progress
from .limits import monthly_limit
from .providers import Adapter
from .reconciliation import read_inputs, record_coverage


class SelectionChanged(Exception):
    """A saved registration or its settings changed after the request was accepted."""


class PreviewChanged(Exception):
    """The confirmed preview no longer describes these inputs."""


class RunProgress(Progress):
    """Per-run callbacks. Only asynchronous workers attach a journal receipt."""

    def __init__(
        self, inventory: dict, resumable: bool, check_selection: Callable[[], None] | None
    ) -> None:
        super().__init__()
        self.stage = "静的解析"
        self.counts = CacheCounts(reused=0, analysed=0)
        self.inventory = inventory
        self.resumable = resumable
        self.check_selection = check_selection
        self.persist: Callable[[sqlite3.Connection, int, bool], None] | None = None


@dataclass(frozen=True, slots=True, repr=False)
class RunOutcome:
    data: dict
    cancelled: bool

    @classmethod
    def finish(cls, data: dict, progress: RunProgress) -> "RunOutcome":
        # A cancelled investigation still has usable static results. Ordinary
        # cancellations must never create a history row.
        cancelled = data.get("investigation", {}).get("reason") == "cancelled"
        if cancelled:
            data["metadata"]["partial"] = True
        else:
            progress.check()
        return cls(data, cancelled)


@dataclass(frozen=True, slots=True, repr=False)
class RunPlan:
    """Hold the original user selection separately from the resolved options."""

    scope: str
    request: Options
    options: Options
    runtime: Runtime | Adapter | None
    invalid_provider: bool
    registration: list[dict] | None

    def progress(
        self,
        inventory: dict,
        saved: Callable[[], dict],
        selection: Callable[[Options], list[dict] | None],
    ) -> RunProgress:
        def check_selection() -> None:
            if self.registration is not None and self.registration != selection(self.request):
                raise SelectionChanged("対象リポジトリが変更されました。画面を更新してください")
            if self.request.settings_revision != projects.settings_revision(self.scope, saved()):
                raise SelectionChanged("接続設定が変更されました。画面を更新してください")

        verify = self.request.use_saved and (
            self.runtime is not None or self.registration is not None
        )
        resumable = (
            not self.options.ai
            and self.options.mode in ("local", "offline")
            and not self.invalid_provider
        )
        return RunProgress(inventory, resumable, check_selection if verify else None)

    def reservation_limit(
        self, initial: str | None, active_scope: Callable[[sqlite3.Connection], str]
    ) -> Callable[[sqlite3.Connection], Decimal | None]:
        # The ledger calls this under the same write lock as the reservation.
        def limit(conn: sqlite3.Connection) -> Decimal | None:
            if active_scope(conn) != self.scope:
                raise ValueError("registration changed")
            latest = projects.read_settings(conn, self.scope)
            if (
                self.request.use_saved
                and self.request.settings_revision != projects.settings_revision(self.scope, latest)
            ):
                raise ValueError("settings changed")
            return monthly_limit(self.options.monthly_usd, initial, latest.get("monthly_usd"))

        return limit

    def verify_preview(self, data: dict) -> None:
        expected = self.options.preview_digest
        if (
            expected
            and expected
            != preview(data, self.options, self.runtime, registration=self.registration)[
                "preview_digest"
            ]
        ):
            raise PreviewChanged

    def run(
        self,
        analyze: Callable[[Options], tuple[dict, Path | dict]],
        execute: Callable[..., None],
        progress: RunProgress,
        *,
        snapshot: Path | None,
        mapping: Path | None,
        keep_partial: bool,
    ) -> RunOutcome:
        data, sources = analyze(self.options)
        progress.check()
        self.verify_preview(data)
        local = None
        if snapshot and mapping and self.options.mode == "local":
            local = read_inputs(data["nodes"], mapping, snapshot, {})
        if self.invalid_provider:
            data["diagnostics"].append(
                {
                    "severity": "warning",
                    "code": "AI_SETTINGS_INVALID",
                    "scope": "AI の設定が不完全なため未実行",
                }
            )
            data["metadata"]["partial"] = True
        if progress.check_selection:
            progress.check_selection()
        if keep_partial or self.registration is not None:
            execute(data, self.options, self.runtime, sources, progress, keep_partial=True)
        else:
            execute(data, self.options, self.runtime, sources, progress)
        if local:
            ids, snap = local
            data["comparison"] = compare(data["nodes"], snap, ids)
            record_coverage(data, snap, comparison=data["comparison"])
        return RunOutcome.finish(data, progress)


def commit_run(
    db: Path,
    scope: str,
    begin_write: Callable[[sqlite3.Connection], None],
    outcome: RunOutcome,
    progress: RunProgress,
) -> dict:
    """The registration check, insertion and optional job receipt share one transaction."""
    progress.stage = "履歴保存"
    data = outcome.data
    encoded = history.encode(data)
    if not outcome.cancelled:
        progress.check()
    with closing(sqlite3.connect(db)) as conn, conn:
        begin_write(conn)
        row = conn.execute(
            "INSERT INTO runs(scope,stamp,count,partial,data) VALUES (?,?,?,?,?)",
            (
                scope,
                datetime.now(UTC).isoformat(),
                len(data["nodes"]),
                bool(data["metadata"].get("partial")),
                encoded,
            ),
        )
        run_id = row.lastrowid
        if run_id is None:
            raise sqlite3.DatabaseError("missing run id")
        if not outcome.cancelled:
            progress.check()
        if progress.persist:
            progress.persist(conn, run_id, outcome.cancelled)
    return {"id": run_id, **({"cancelled": True} if outcome.cancelled else {})}
