"""Static AWS SDK for PHP calls, scoped to one entry point and local helpers."""

import re

from tree_sitter import Language, Parser
from tree_sitter_php import language_php

CLIENTS = {
    r"Aws\S3\S3Client": "s3",
    r"Aws\Sqs\SqsClient": "sqs",
    r"Aws\DynamoDb\DynamoDbClient": "dynamodb",
}


def php_calls(path, symbol, base=None, seen=None, depth=0, entry=None):
    from .local_imports import resolve_local

    base = base or path.parent
    if seen is None:
        seen = set()
    if depth > 8 or len(seen) >= 64 or (path, symbol) in seen:
        return
    seen.add((path, symbol))
    includes = set()
    from .python_ops import OPS

    root = Parser(Language(language_php())).parse(path.read_bytes()).root_node
    if root.has_error:
        return

    def text(n):
        return n.text.decode() if n else ""

    def child(n, k):
        return n.child_by_field_name(k)

    def literal(n):
        match = re.fullmatch(r"""(['"])([A-Za-z_]\w*)\1""", text(n))
        return match[2] if match else None

    aliases = {}
    functions = {}
    for n in root.named_children:
        if n.type == "expression_statement":
            match = re.fullmatch(
                r"""(?:require|include)(?:_once)?\s*(?:\(\s*)?(?:__DIR__\s*\.\s*(['"])/([\w./-]+\.php)\1|(['"])([\w./-]+\.php)\3)\s*\)?\s*;""",
                text(n),
            )
            if match:
                target = resolve_local(base, path.parent, match[2] or match[4], (".php",))
                if target:
                    includes.add(target)
        if n.type == "namespace_definition":
            return
        if n.type == "namespace_use_declaration":
            for part in n.named_children:
                if part.type != "namespace_use_clause":
                    return
                ns = text(part.named_children[0]).lstrip("\\")
                name = text(child(part, "alias")) or ns.split("\\")[-1]
                aliases[name] = ns
        if n.type == "function_definition":
            name = text(child(n, "name"))
            if name in functions:
                return
            functions[name] = n
        if (
            n.type == "return_statement"
            and n.named_children
            and n.named_children[0].type == "anonymous_function"
        ):
            functions["<closure>"] = n.named_children[0]
    if symbol not in functions:
        return
    start = entry or functions[symbol].start_point.row + 1
    visited = set()

    def trace(name):
        if name in visited or name not in functions:
            return
        visited.add(name)
        values = {}

        def resolve(n):
            if n.type == "variable_name":
                return values.get(text(n))
            if n.type == "object_creation_expression":
                klass = text(n.named_children[0])
                service = CLIENTS.get(
                    klass[1:] if klass.startswith("\\") else aliases.get(klass, klass)
                )
                if service:
                    return ("client", service)
            match = re.fullmatch(
                r"""(?:\\?getenv\(\s*(['"])(\w+)\1\s*\)|\$_ENV\[\s*(['"])(\w+)\3\s*\])""", text(n)
            )
            if match:
                return ("env", match[2] or match[4])
            if n.type == "array_creation_expression":
                params = {}
                for pair in n.named_children:
                    if pair.type == "comment":
                        continue
                    if len(pair.named_children) != 2 or pair.type != "array_element_initializer":
                        return None
                    k, v = pair.named_children
                    key = literal(k)
                    if not key or key in params:
                        return None
                    params[key] = resolve(v)
                return ("params", params)
            return None

        for stmt in child(functions[name], "body").named_children:
            if stmt.type == "comment":
                continue
            if (
                stmt.type not in {"expression_statement", "return_statement"}
                or not stmt.named_children
            ):
                break
            expr = stmt.named_children[0]
            target = None
            if expr.type == "assignment_expression":
                left = child(expr, "left")
                if left.type != "variable_name":
                    break
                target = text(left)
                expr = child(expr, "right")
            if expr.type == "function_call_expression":
                called = text(child(expr, "function"))
                if called in functions:
                    yield from trace(called)
                elif called.isidentifier() and len(includes) == 1:
                    yield from php_calls(next(iter(includes)), called, base, seen, depth + 1, start)
            if expr.type == "member_call_expression":
                client = resolve(child(expr, "object"))
                args = child(expr, "arguments").named_children
                if (
                    client
                    and client[0] == "client"
                    and len(args) == 1
                    and len(args[0].named_children) == 1
                ):
                    params = resolve(args[0].named_children[0])
                    for op in OPS.values():
                        if client[1] != op[0] or text(child(expr, "name")).lower() != op[1].lower():
                            continue
                        if params and params[0] == "params":
                            env = params[1].get(op[2])
                            if env and env[0] == "env":
                                yield (
                                    env[1],
                                    op,
                                    expr.start_point.row + 1,
                                    start,
                                    path.relative_to(base).as_posix(),
                                )
            if target:
                values[target] = resolve(expr)
            if stmt.type == "return_statement":
                break

    yield from trace(symbol)
