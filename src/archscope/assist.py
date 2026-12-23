"""Bedrock gets only allowlisted operation and service enums. Never transmit user strings."""

import ast
import hashlib
import json
import re
import sqlite3
from contextlib import closing

from .python_ops import OPS

PROMPT = """Review possible AWS SDK calls. Each entry is an unverified method in
the handler and an environment reference to a resource of a compatible type.
Select plausible associations only. Do not assert runtime traffic. If unsure omit.
Return JSON {"proposals":[{"from":"n0","to":"n1","operation":"PutItem","evidence_ids":["e0"]}]}.
Use only IDs and operations in the request. No other fields or text. Input: """


def hints(base, handler):
    if not isinstance(handler, str) or not re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*", handler):
        return
    from .sdk_hints import nonpython

    yield from nonpython(base, handler)
    module, name = handler.split(".")
    path = base / (module + ".py")
    if (
        not path.is_file()
        or not path.resolve().is_relative_to(base)
        or path.stat().st_size > 1024**2
    ):
        return
    if any((base / (module + ext)).exists() for ext in (".ts", ".js", ".php")):
        return
    try:
        source = path.read_bytes()
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return
    functions = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == name]
    if len(functions) != 1:
        return
    digest = hashlib.sha256(source).hexdigest()
    for node in ast.walk(functions[0]):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in OPS
        ):
            yield OPS[node.func.attr], path.name, node.lineno, digest, node.col_offset


def candidates(base, graph, operations):
    found = {(o["from"], o["operation"], o["source"]["operation_line"]) for o in operations}
    for r in graph.resources.values():
        if r.type != "AWS::Lambda::Function" or r.condition_state != "true":
            continue
        props = r.evaluated_properties
        handler = props.property("Handler") or props.property("handler")
        if not handler:
            continue
        refs = {}
        for ref in graph.references.values():
            if (
                ref.source_entity != r.id
                or ref.status != "resolved"
                or len(ref.resolved_target_ids) != 1
            ):
                continue
            if ref.path[-3:-1] != ("Environment", "Variables") and ref.path[-4:-1] != (
                "environment",
                0,
                "variables",
            ):
                continue
            dest = graph.resources.get(ref.resolved_target_ids[0])
            if dest and dest.condition_state == "true":
                refs.setdefault(dest.type, []).append((dest.id, ref.id))
        for op, file, line, digest, column in hints(base, handler.value):
            if (r.id, op[1], line) in found or len(refs.get(op[3], [])) != 1:
                continue
            target, rid = refs[op[3]][0]
            yield {
                "from": r.id,
                "to": target,
                "operation": op[1],
                "reference": rid,
                **(
                    {
                        "handler_symbol": handler.value.split(".")[1]
                        if handler.value != file
                        else "<closure>"
                    }
                    if not file.endswith(".py")
                    else {}
                ),
                "column": column,
                "source_digest": digest,
                "file": file,
                "line": line,
            }


def prepare(rows):
    aliases = {}
    requests = []
    for i, row in enumerate(rows):
        for key in ("from", "to"):
            aliases.setdefault(row[key], f"n{len(aliases)}")
        if row["operation"] not in {op[1] for op in OPS.values()} | REVIEW_OPS:
            raise ValueError("invalid operation")
        requests.append(
            {
                "from": aliases[row["from"]],
                "to": aliases[row["to"]],
                "operation": row["operation"],
                "evidence_ids": [f"e{i}"],
            }
        )
    return requests


def validate(response, requests):
    if (
        not isinstance(response, dict)
        or set(response) != {"proposals"}
        or not isinstance(response["proposals"], list)
    ):
        raise ValueError("invalid proposals")
    indices = []
    for proposal in response["proposals"]:
        if proposal not in requests:
            raise ValueError("unsupported proposal")
        index = requests.index(proposal)
        if index not in indices:
            indices.append(index)
    return indices


def assist(rows, model, region, cache, *, client, namespace="", intent=()):
    requests = prepare(rows)
    if not requests:
        return [], {"calls": 0}
    task = "Focus: " + ",".join(intent) + ". " if intent else ""
    prompt = task + PROMPT + json.dumps(requests, sort_keys=True)
    if any(r["operation"] in REVIEW_OPS for r in requests):
        prompt = (
            task
            + "Review only these supplied candidates. DynamicHTTP and DynamicDB are syntactic calls without known hosts. TerraformReference and StackReference are conditional IaC references only. SDK calls are unverified. Select plausible candidates unchanged. Never claim runtime traffic. Return JSON with proposals only. "
            + json.dumps(requests, sort_keys=True)
        )
    if len(prompt) > 12000:
        raise ValueError("batch too large")
    key = hashlib.sha256(
        json.dumps([namespace, model, region, prompt, rows], sort_keys=True).encode()
    ).hexdigest()
    with closing(sqlite3.connect(cache)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS proposals (digest TEXT PRIMARY KEY, response TEXT NOT NULL)"
        )
        cached = db.execute("SELECT response FROM proposals WHERE digest=?", (key,)).fetchone()
        if cached:
            data = json.loads(cached[0])
            usage = {"calls": 0, "cache_hit": True}
        else:
            reply = client.converse(
                modelId=model,
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": 1024},
            )
            data = json.loads(reply["output"]["message"]["content"][0]["text"])
            usage = {
                "calls": 1,
                "cache_hit": False,
                "input_tokens": reply["usage"]["inputTokens"],
                "output_tokens": reply["usage"]["outputTokens"],
            }
        indices = validate(data, requests)
        if not cached:
            db.execute("INSERT OR REPLACE INTO proposals VALUES (?,?)", (key, json.dumps(data)))
            db.commit()
    return [dict(rows[i], assessment="inferred") for i in indices], usage


REVIEW_OPS = {"TerraformReference", "StackReference", "DynamicHTTP", "DynamicDB"}


def dependency_reference(data, edge):
    refs = data.get("references", {})
    source, target = edge["source_id"], edge["target_id"]
    ids = [edge["reference"]] if edge.get("reference") else []
    if not ids and edge.get("rule_id") == "cloudformation.reference":
        for key in edge.get("evidence_ids", []):
            evidence = data.get("evidence", {}).get(key, {})
            if evidence.get("entity_id") == source:
                ids.extend(evidence.get("reference_ids", []))
    for key in ids:
        ref = refs.get(key, {})
        if ref.get("source_entity") != source:
            continue
        resolved = ref.get("resolved_target_ids") or []
        if resolved == [target]:
            return ref
        # A nested stack Output can resolve to a child. Only review the direct stack edge.
        if (
            len(resolved) == 1
            and ref.get("direct_target_id") == target
            and data["nodes"][target].get("type") == "AWS::CloudFormation::Stack"
        ):
            return ref
    return None


def review_rows(data):
    """Only review existing conditional edges. Never manufacture endpoints."""
    for edge in data["edges"]:
        if edge["status"] != "conditional":
            continue
        a, b = edge["source_id"], edge["target_id"]
        src, dst = data["nodes"].get(a), data["nodes"].get(b)
        if not src or not dst or "false" in {src.get("state"), dst.get("state")}:
            continue
        if edge["kind"] == "DEPENDENCY" and (ref := dependency_reference(data, edge)):
            origin = ref.get("source") or {}
            op = (
                "TerraformReference"
                if (
                    edge.get("rule_id") == "terraform.expression"
                    or ref.get("kind") == "TERRAFORM_REFERENCE"
                    or str(origin.get("template", "")).endswith((".tf", ".tf.json"))
                )
                else "StackReference"
            )
        elif (
            edge["kind"] in {"DB", "HTTP"}
            and dst["logical_id"] == edge["kind"] + " (動的)"
            and dst["source"]["template"].endswith(".php")
        ):
            origin = dst["source"]
            op = "Dynamic" + edge["kind"]
        else:
            continue
        if not origin.get("line") or not origin.get("template"):
            continue
        yield {
            "from": a,
            "to": b,
            "operation": op,
            "file": origin["template"],
            "line": origin["line"],
            "review_edge": edge["id"],
        }


def with_review(data, repo):
    result = dict(data)
    rows = result["candidates"] = list(data.get("candidates", []))
    hashes = {}
    for item in review_rows(data):
        if len(rows) >= 32:
            result["diagnostics"] = [
                *data["diagnostics"],
                {"code": "REVIEW_LIMIT", "severity": "warning"},
            ]
            break
        file = item["file"]
        base = repo
        if isinstance(repo, dict):
            key, _, file = file.partition("/")
            base = repo.get(key)
            if not base:
                continue
        path = (base / file).resolve()
        if not path.is_relative_to(base) or not path.is_file() or path.stat().st_size > 2**21:
            continue
        if path not in hashes:
            hashes[path] = hashlib.sha256(path.read_bytes()).hexdigest()
        rows.append(dict(item, source_digest=hashes[path]))
    return result
