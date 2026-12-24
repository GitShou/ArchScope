"""Compare the same labeled SDK calls with and without investigation. Offline by default."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

from .analysis import analyze_project
from .cloud import Options, execute
from .investigation_plan import expand_candidates
from .providers import Adapter, environment


class Simulation(Adapter):
    """Exercise both true and false suggestions without consulting the answer key."""

    def converse(self, **kwargs):
        reply = super().converse(**kwargs)
        text = kwargs["messages"][0]["content"][0]["text"]
        payload = json.loads(text.rsplit("\n", 1)[1])
        # Deliberately naive replay. A named SDK argument alone is insufficient
        # to distinguish a local lookalike from a real AWS client.
        picks = [
            p
            for p in payload["eligible"]
            if payload["observations"][p["evidence_ids"][0]].get("explicit_destination")
        ]
        decision = {"action": next(iter(payload["available"]), "stop"), "proposals": picks}
        reply["output"]["message"]["content"][0]["text"] = json.dumps(decision)
        return reply


def score(predictions: set, gold: dict) -> dict:
    positive = {tuple(row) for row in gold["positive"]}
    negative = {tuple(row) for row in gold["negative"]}
    if not positive or positive & negative or predictions - (positive | negative):
        raise ValueError("incomplete or contradictory truth set")
    hits = len(positive & predictions)
    return {
        "true_positive": hits,
        "false_positive": len(negative & predictions),
        "false_negative": len(positive - predictions),
        "precision": hits / len(predictions) if predictions else None,
        "recall": hits / len(positive),
    }


def compare(base: Path, options: Options, env: str) -> dict:
    if options.mode != "local" or not options.investigation or not options.ai or options.additional:
        raise ValueError("requires local single-target investigation")
    runtime = options.check(env)
    if runtime.provider == "mock":
        if options.switch_round:
            raise ValueError("mock evaluation uses one simulated policy")
        runtime = Simulation("mock", options)
    start = perf_counter()
    graph = analyze_project(base, None, preview=True)
    expand_candidates(graph, base, False)
    labels = {k: n["logical_id"] for k, n in graph["nodes"].items()}
    if len(set(labels.values())) != len(labels) or graph["metadata"].get("partial"):
        raise ValueError("ambiguous or incomplete benchmark fixture")

    def relations(rows):
        return {
            (labels[r["from"]], labels[r["to"]], r["operation"])
            for r in rows
            if not r.get("review_edge")
        }

    static = relations(graph["code_operations"])
    pending = relations(graph["candidates"])
    truth = (base / "truth.json").read_bytes().replace(b"\r\n", b"\n")
    gold = json.loads(truth)
    score(static | pending, gold)
    mid = perf_counter()
    execute(graph, options, runtime, base)
    end = perf_counter()
    inferred = relations(x for x in graph["inferred"] if not x.get("conflict"))
    usage = graph["ai_usage"]
    return {
        "truth_sha256": hashlib.sha256(truth).hexdigest(),
        "version": gold["version"],
        "static": {
            **score(static, gold),
            "unresolved": len(pending - static),
            "elapsed_seconds": round(mid - start, 4),
            "estimated_usd": "0",
            "stop_reason": "static_only",
        },
        "combined": {
            **score(static | inferred, gold),
            "unresolved": len(pending - static - inferred),
            "elapsed_seconds": round(end - start, 4),
            "investigation_seconds": round(end - mid, 4),
            "provider": runtime.provider,
            "simulation": runtime.provider == "mock",
            "estimated_usd": "0" if runtime.provider == "mock" else usage.get("estimated_usd"),
            "reserved_usd": usage.get("reserved_usd"),
            "usage_unknown": usage.get("usage_unknown", False),
            "api_attempts": usage["api_attempts"],
            "models": usage.get("models", []),
            "stop_reason": graph["investigation"]["reason"],
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider", choices=["mock", "codex", "bedrock", "openai"], default="mock"
    )
    parser.add_argument("--environment", choices=["personal", "company"])
    parser.add_argument("--model", default="")
    parser.add_argument("--rounds", type=int, default=5)
    for name in ("input-rate", "output-rate", "budget-usd", "bedrock-region"):
        parser.add_argument("--" + name, default="")
    parser.add_argument("--bedrock-profile")
    parser.add_argument("--bedrock-endpoint")
    args = vars(parser.parse_args())
    env = environment(args.pop("environment"))
    model = args.pop("model")
    if args["provider"] != "mock":
        args[args["provider"] + "_model"] = model
    opts = Options(ai=True, investigation=True, **args)
    base = Path("examples/ai-comparison").resolve()
    result = compare(base, opts, env)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
