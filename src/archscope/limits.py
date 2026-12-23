"""Project-scoped metering for web runs, and opt-in in-memory AWS snapshots."""

import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from time import monotonic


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
            row = c.execute(
                "SELECT total FROM monthly WHERE scope=? AND month=?", (self.scope, month)
            ).fetchone()
            total = Decimal(row[0] if row else 0) + amount
            if limit is not None and total > limit:
                raise ValueError("budget")
            if amount:
                c.execute(
                    "INSERT OR REPLACE INTO monthly VALUES(?,?,?)", (self.scope, month, str(total))
                )
            return month, str(total)


def metered(runtime, maximum, call):
    budget = getattr(runtime, "monthly", None)
    if not budget:
        return call()
    ledger, limit = budget
    month, _ = ledger.update(maximum, limit)
    # If usage is lost after dispatch, retain the reservation for this UTC month.
    response = call()
    usage = response["usage"]
    a = usage.get("inputTokens", usage.get("input_tokens"))
    b = usage.get("outputTokens", usage.get("output_tokens"))
    if type(a) != int or type(b) != int or min(a, b) < 0:
        raise ValueError("usage")
    actual = (a * runtime.input_rate + b * runtime.output_rate) / 1000000
    ledger.update(actual - maximum, month=month)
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
