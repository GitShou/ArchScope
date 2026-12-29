"""One optional model change in an investigation, under a single run budget."""

import re
from decimal import Decimal
from typing import Any

from .limits import Usage
from .providers import select


def configure_switch(runtime, opts, env: str) -> None:
    """Validate the second model with the same provider and destination as the first."""
    model = opts.switch_model
    pattern = (
        r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,2047}"
        if runtime.provider == "bedrock"
        else r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}"
    )
    if model == runtime.model or not re.fullmatch(pattern, model):
        raise ValueError("switch model")
    if runtime.metered and not all(
        re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)
        for value in (opts.switch_input_rate, opts.switch_output_rate)
    ):
        raise ValueError("switch prices")
    second = select(
        opts.model_copy(
            update={
                "provider": runtime.provider,
                "bedrock_model": model,
                "openai_model": model,
                "codex_model": model,
                "input_rate": opts.switch_input_rate,
                "output_rate": opts.switch_output_rate,
            }
        ),
        env,
    )
    if runtime.provider == "mock":
        second.model = model
    runtime.switch = (opts.switch_round, second)


def _schedule(runtime):
    yield 1, runtime
    if hasattr(runtime, "switch"):
        yield runtime.switch


def model_schedule(runtime) -> list[dict]:
    rows = []
    for start, client in _schedule(runtime):
        row = {"start_round": start, "model": client.model}
        if client.metered:
            row.update(input_rate=str(client.input_rate), output_rate=str(client.output_rate))
        rows.append(row)
    return rows


class InvestigationModels:
    """Clients keep separate measurements but share cancellation, ledger and remaining budget."""

    def __init__(self, runtime: Any) -> None:
        self.primary = runtime
        self.budget = runtime.limit
        self.clients = dict(_schedule(runtime))
        self.reports: dict[int, dict[str, Any]] = {}
        self.last_round = 0

    def _start(self, step: int) -> int:
        return max(start for start in self.clients if start <= step)

    def model_for(self, step: int) -> str:
        return self.clients[self._start(step)].model

    def _totals(self) -> Usage:
        total = Usage()
        for client in self.clients.values():
            usage = client.usage
            total.input_tokens += usage.input_tokens
            total.output_tokens += usage.output_tokens
            total.estimated_usd += usage.estimated_usd
            total.measured |= usage.measured
            total.unknown |= usage.unknown
            if usage.reserved_usd is not None:
                total.reserved_usd = (total.reserved_usd or Decimal(0)) + usage.reserved_usd
        return total

    def converse(self, step: int, usage: dict, *, messages, inferenceConfig):
        if step != self.last_round + 1:
            raise ValueError("round")
        start = self._start(step)
        client = self.clients[start]
        client.check_cancel = self.primary.check_cancel
        client.check_selection = getattr(self.primary, "check_selection", None)
        if client.check_cancel:
            client.check_cancel()
        total = self._totals()
        if total.unknown or total.reserved_usd is not None:
            raise ValueError("usage")
        if client.metered:
            client.limit = self.budget - total.estimated_usd
            client.monthly = getattr(self.primary, "monthly", None)
        self.last_round = step
        row = self.reports.setdefault(
            start, {"start_round": start, "model": client.model, "requests": 0, "api_attempts": 0}
        )
        client.calls = 0
        row["requests"] += 1
        try:
            return client.converse(
                modelId=client.model, plan=True, messages=messages, inferenceConfig=inferenceConfig
            )
        finally:
            row["api_attempts"] += client.calls
            client.usage.report(row, metered=client.metered)
            usage["models"] = list(self.reports.values())
            usage["api_attempts"] = sum(r["api_attempts"] for r in self.reports.values())
            self._totals().report(usage, metered=client.metered)
