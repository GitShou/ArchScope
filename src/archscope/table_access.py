"""Static table references. A shared declaration is not a shared running database."""

import re
from collections import defaultdict

from .server_values import arguments, field, property_name


def pg_table(sql, operation):
    """One simple, unquoted relation. Avoid guessing through subqueries and SQL strings."""
    if len(sql) > 8192:
        return
    sql = sql.strip().removesuffix(";")
    if any(token in sql for token in (";", "--", "/*", '"', "\\")):
        return
    prefix = {
        "SELECT": r"SELECT\s+[^'();]*?\s+FROM",
        "UPDATE": "UPDATE",
        "DELETE": r"DELETE\s+FROM",
        "INSERT": r"INSERT\s+INTO",
    }.get(operation)
    if not prefix:
        return
    if operation == "SELECT":
        # Permit simple aggregates, but never a nested SELECT.
        sql = re.sub(
            r"\b(?:count|sum|avg|min|max)\s*\([\w.*\s]+\)", "aggregate", sql, flags=re.IGNORECASE
        )
    match = re.match(
        prefix + r"\s+([a-z_][a-z0-9_]{0,62}(?:\.[a-z_][a-z0-9_]{0,62})?)(?=\s|$|\()",
        sql,
        re.IGNORECASE | re.ASCII,
    )
    if not match:
        return
    rest = sql[match.end() :].lstrip()
    if (
        operation == "SELECT"
        and rest
        and not re.match(r"(?:WHERE|GROUP|ORDER|LIMIT|OFFSET|HAVING|FOR)\b", rest, re.IGNORECASE)
    ):
        return
    if operation == "UPDATE" and not re.match(r"SET\b", rest, re.IGNORECASE):
        return
    return match[1].lower()


def cli_queries(module):
    """Local calls reachable from a top-level command-line entry, including pg callbacks."""
    entries = []
    children = defaultdict(list)
    for call, owner, _ in module.calls:
        args = arguments(call)
        fn = field(call, "function")
        if not owner:
            for arg in args:
                source = field(arg, "object") if arg.type == "subscript_expression" else arg
                if (
                    property_name(source) == "argv"
                    and module.value(field(source, "object")).kind == "process"
                ):
                    func = module.value(fn)
                    if func.kind == "function" and func.module is module:
                        entries.append((func.node.id, call.start_point.row + 1))
                    break
        elif property_name(fn) == "query":
            db = module.value(field(fn, "object"))
            if db.kind == "database" and db.name == "PostgreSQL":
                children[owner].append(("query", call.id))
                if len(args) > 1:
                    callback = module.value(args[-1])
                    if callback.kind == "function" and callback.module is module:
                        children[owner].append(("call", callback.node.id))
        elif fn.type == "identifier":
            func = module.value(fn)
            if func.kind == "function" and func.module is module:
                children[owner].append(("call", func.node.id))
    if len(entries) != 1:
        return {}
    entry, line = entries[0]
    pending = [entry]
    seen: set[int] = set()
    result = {}
    while pending and len(seen) < 256:
        owner = pending.pop()
        if owner in seen:
            continue
        seen.add(owner)
        for kind, key in children[owner]:
            if kind == "query":
                result[key] = line
            else:
                pending.append(key)
    return result


def table_step(site, repo, row):
    """Anchor the node to the definition, and each flow/evidence site to its own use."""
    name = row["table"]
    anchor = row["definition"]
    label = f"{row['service']} ・ {name}（論理表）"
    node = site.step(repo, anchor, "database", label)["node"]
    return site.step(
        repo,
        row,
        "database",
        f"{row['label']} ・ {name}",
        node=node,
        status="unresolved",
        reason="同じ定義に基づく論理表です。実際の DB 接続先は未確認です",
    )
