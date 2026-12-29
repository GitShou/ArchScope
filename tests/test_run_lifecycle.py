"""A single execution may produce at most one complete run and journal transaction."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from archscope import bedrock_check, ci_cloud, projects
from archscope.cloud import Options
from archscope.diagram_revision import DiagramKey
from archscope.limits import BudgetExceeded, Ledger, Usage, request_cost
from archscope.run_lifecycle import (
    RunOutcome,
    RunPlan,
    RunProgress,
    SelectionChanged,
    commit_run,
)


def test_request_limit_and_monthly_limit_are_distinct_before_dispatch(tmp_path):
    runtime = SimpleNamespace(input_rate=Decimal(1), output_rate=Decimal(1), limit=Decimal(0))
    with pytest.raises(BudgetExceeded) as denied:
        request_cost(runtime, 1, 1)
    assert denied.value.period == "run"
    ledger = Ledger(tmp_path / "ledger.db", "scope")
    with pytest.raises(BudgetExceeded) as refused:
        ledger.update(Decimal("0.01"), Decimal(0))
    assert refused.value.period == "monthly"
    assert ledger.update(0)[1] == "0"


@pytest.mark.parametrize("refused", [True, False])
def test_budget_identity_does_not_depend_on_text(monkeypatch, refused):
    error = BudgetExceeded("run") if refused else ValueError("budget")
    if refused:
        error.args = ("different message",)
    monkeypatch.setattr(ci_cloud, "assist", Mock(side_effect=error))
    runtime = SimpleNamespace(model="m", region="r", calls=0, usage=Usage())
    report = ci_cloud._infer(runtime, None, [])
    assert report["code"] == ("BEDROCK_BUDGET" if refused else "BEDROCK_FAILED")
    assert ("予算" in bedrock_check.explain(error, "invoke")) is refused
    assert runtime.calls == 0


@pytest.mark.parametrize("changed", ["settings", "repository"])
def test_selection_is_rechecked_before_dispatch(tmp_path, changed):
    settings = {"verify_on_run": True}
    scope = "sample"
    request = Options(use_saved=True, settings_revision=projects.settings_revision(scope, settings))
    plan = RunPlan(scope, request, Options(), None, False, [{"id": "A"}])
    selected = [{"id": "A"}]
    progress = plan.progress({}, lambda: settings, lambda _: selected)
    dispatch = Mock()

    def scan(_):
        if changed == "settings":
            settings["verify_on_run"] = False
        else:
            selected[0]["id"] = "B"
        return {"metadata": {}, "nodes": {}}, tmp_path

    with pytest.raises(SelectionChanged):
        plan.run(scan, dispatch, progress, mapping=None, snapshot=None, keep_partial=True)
    dispatch.assert_not_called()


def test_receipt_failure_rolls_back_history_and_receipt(tmp_path):
    db = tmp_path / "runs.db"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY,scope,stamp,count,partial,data)")
        conn.execute("CREATE TABLE receipts(run INTEGER)")

    progress = RunProgress({}, False, None)
    outcome = RunOutcome.finish({"metadata": {}, "nodes": {}}, progress)

    def receipt(conn, run_id, cancelled):
        conn.execute("INSERT INTO receipts VALUES(?)", (run_id,))
        raise sqlite3.OperationalError("journal unavailable")

    def begin(conn):
        conn.execute("BEGIN IMMEDIATE")

    progress.persist = receipt
    with pytest.raises(sqlite3.OperationalError):
        commit_run(db, "s", begin, outcome, progress)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM runs").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM receipts").fetchone() == (0,)


def test_named_diagram_key_preserves_legacy_storage_and_digest_input():
    key = DiagramKey("catalog", 21, 0, "api", True, "d-1")
    assert tuple(key) == ("catalog", 21, 0, "api", True, "d-1")
    assert json.dumps(key.working_copy()) == '["catalog", 21, 0, "api", true, "work"]'
    assert key.diagram == "d-1"
