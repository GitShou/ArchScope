"""Project-scoped metering for web runs, and opt-in in-memory AWS snapshots."""

import sqlite3
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Literal


class BudgetExceeded(ValueError):
    """A priced request was refused before inference. Preserve the legacy message."""

    def __init__(self, period: Literal["run", "monthly"]) -> None:
        super().__init__("budget")
        self.period = period


def prices(args) -> tuple[Decimal, Decimal, Decimal]:
    """Validate per-million input and output rates and the per-run USD limit."""
    try:
        rates = (
            Decimal(str(args.input_rate)),
            Decimal(str(args.output_rate)),
            Decimal(str(args.budget_usd)),
        )
    except InvalidOperation as exc:
        raise ValueError("price") from exc
    if not all(p.is_normal() and 0 < p <= 1000000 for p in rates):
        raise ValueError("limits")
    return rates


def monthly_limit(
    requested: str | None, saved: str | None, current: str | None = None
) -> Decimal | None:
    """An empty value sets no limit. An explicit '0' blocks billable requests."""
    return min((Decimal(value) for value in (requested, saved, current) if value), default=None)


def token_cost(runtime, inputs: int, outputs: int) -> Decimal:
    return (inputs * runtime.input_rate + outputs * runtime.output_rate) / 1000000


def request_cost(runtime, inputs: int, max_outputs: int) -> Decimal:
    """Check the per-run limit before reserving monthly spend or dispatching inference."""
    maximum = token_cost(runtime, inputs, max_outputs)
    if maximum > runtime.limit:
        raise BudgetExceeded("run")
    return maximum


class Ledger:
    def __init__(self, db, scope):
        self.db, self.scope = db, scope
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS monthly(scope TEXT,month TEXT,total TEXT,PRIMARY KEY(scope,month))"
            )

    def update(self, amount, limit=None, month=None):
        month = month or datetime.now(UTC).strftime("%Y-%m")
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            if callable(limit):
                # Read the current cap under the same lock as the reservation.
                limit = limit(c)
            row = c.execute(
                "SELECT total FROM monthly WHERE scope=? AND month=?", (self.scope, month)
            ).fetchone()
            previous = Decimal(row[0] if row else 0)
            # Compare with the remaining allowance before addition can round down.
            if limit is not None and amount > limit - previous:
                raise BudgetExceeded("monthly")
            total = previous + amount
            if amount:
                c.execute(
                    "INSERT OR REPLACE INTO monthly VALUES(?,?,?)", (self.scope, month, str(total))
                )
            return month, str(total)


@dataclass
class Usage:
    """Count measured tokens independently of whether the proposed results are usable."""

    input_tokens: int = 0
    output_tokens: int = 0
    estimated_usd: Decimal = Decimal(0)
    measured: bool = False
    unknown: bool = False
    reserved_usd: Decimal | None = None

    def add(self, raw: object, runtime) -> Decimal:
        if not isinstance(raw, dict):
            raise TypeError("usage")
        a = raw.get("inputTokens", raw.get("input_tokens"))
        b = raw.get("outputTokens", raw.get("output_tokens"))
        if type(a) != int or type(b) != int or min(a, b) < 0:
            raise ValueError("usage")
        amount = token_cost(runtime, a, b)
        self.input_tokens += a
        self.output_tokens += b
        self.estimated_usd += amount
        self.measured = True
        self.unknown = False
        return amount

    def report(self, usage: dict, *, metered: bool) -> None:
        if self.measured:
            usage.update(input_tokens=self.input_tokens, output_tokens=self.output_tokens)
            if metered:
                usage["estimated_usd"] = str(self.estimated_usd)
        if self.unknown:
            usage["usage_unknown"] = True
        if self.reserved_usd is not None:
            usage["reserved_usd"] = str(self.reserved_usd)


def check_dispatch(runtime) -> None:
    """Recheck saved settings immediately before sending, never during settlement."""
    if validate := getattr(runtime, "check_selection", None):
        validate()
    if check := getattr(runtime, "check_cancel", None):
        check()


def metered(runtime, maximum, call):
    budget = getattr(runtime, "monthly", None)
    check = getattr(runtime, "check_cancel", None)
    if budget:
        ledger, limit = budget
        month, _ = ledger.update(maximum, limit)
        runtime.usage.reserved_usd = maximum
    try:
        check_dispatch(runtime)
    except Exception:
        # The reservation can outlast a cancellation or settings change.
        # Any failed preflight is still before dispatch. Return it in full.
        if budget:
            ledger.update(-maximum, month=month)
            runtime.usage.reserved_usd = None
        raise
    # If usage is lost after dispatch, retain the reservation for this UTC month.
    runtime.calls += 1
    runtime.usage.unknown = True
    response = call()
    actual = runtime.usage.add(response["usage"], runtime)
    if budget:
        ledger.update(actual - maximum, month=month)
        runtime.usage.reserved_usd = None
    # A late response still incurs its measured cost. Do not reuse its proposal.
    if check:
        check()
    return response


def inventory(fetch, opts, target, allowance, progress):
    cache = getattr(progress, "inventory", None)
    stacks = tuple(sorted(set(target.stacks.values()))) if opts.mode == "verify" else ()
    key = (target.profile, target.account, target.region, stacks)
    if cache is not None and opts.cache_minutes and key in cache:
        ts, data = cache[key]
        if monotonic() - ts < opts.cache_minutes * 60:
            return {**deepcopy(data), "calls": 0, "cached": True}
    result = fetch(
        target.account,
        target.region,
        target.profile or None,
        allowance,
        **({"stacks": stacks} if stacks else {}),
    )
    if check := getattr(progress, "check", None):
        check()
    if (
        cache is not None
        and opts.cache_minutes
        and result["coverage"]
        and all(x == "complete" for x in result["coverage"].values())
    ):
        if len(cache) >= 32:
            cache.pop(next(iter(cache)))
        cache[key] = (monotonic(), deepcopy(result))
    elif cache is not None:
        cache.pop(key, None)
    return result
