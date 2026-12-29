"""Static SDK calls in JavaScript and TypeScript entry points and local helpers."""

import re
from pathlib import Path

from .local_imports import resolve_local
from .sdk_operations import OPS


def text(node):
    return node.text.decode() if node else ""


def child(node, key):
    return node.child_by_field_name(key) if node else None


def _bind(decl, scope, imports, functions):
    for v in decl.named_children:
        name = text(child(v, "name"))
        expr = child(v, "value")
        if expr and expr.type == "new_expression":
            scope[name] = imports.get(text(child(expr, "constructor")))
        elif expr and expr.type == "arrow_function":
            functions[name] = expr


def _imports(node, root, path, helpers, imports):
    module = text(child(node, "source"))[1:-1]
    if module.startswith("./") and not text(node).startswith("import type "):
        target = resolve_local(root, path.parent, module, (".js", ".ts"))
        if target:
            for clause in node.named_children:
                for group in clause.named_children:
                    for spec in group.named_children:
                        original = text(child(spec, "name"))
                        if original and not text(spec).startswith("type "):
                            helpers[text(child(spec, "alias")) or original] = (
                                target,
                                original,
                            )
    if module not in {"@aws-sdk/client-" + s for s in ("s3", "sqs", "dynamodb")}:
        return
    for clause in node.named_children:
        for group in clause.named_children:
            for spec in group.named_children:
                name = text(child(spec, "name"))
                imports[text(child(spec, "alias")) or name] = (module.split("-")[-1], name)


def _send_operation(call, func, scope, imports):
    if text(child(func, "property")) != "send":
        return None
    receiver = scope.get(text(child(func, "object")))
    args = child(call, "arguments").named_children
    if not receiver or len(args) != 1 or args[0].type != "new_expression":
        return None
    cmd = imports.get(text(child(args[0], "constructor")))
    params = child(args[0], "arguments")
    if not params or len(params.named_children) != 1 or params.named_children[0].type != "object":
        return None
    fields = params.named_children[0].named_children
    if any(x.type != "pair" for x in fields):
        return None
    for op in OPS.values():
        service = op[0]
        cl = {"s3": "S3", "sqs": "SQS", "dynamodb": "DynamoDB"}[service]
        if receiver != (service, cl + "Client") or cmd != (service, op[1] + "Command"):
            continue
        keys = [text(child(x, "value")) for x in fields if text(child(x, "key")) == op[2]]
        if len(keys) == 1 and (m := re.fullmatch(r"process\.env\.(\w+)!?", keys[0])):
            return m[1], op
    return None


def _declarations(tree, root, path):
    helpers: dict[str, tuple[Path, str]] = {}
    exported = set()
    imports: dict[str, tuple[str, str]] = {}
    functions = {}
    clients: dict[str, tuple[str, str] | None] = {}

    for node in tree.named_children:
        if node.type == "import_statement":
            _imports(node, root, path, helpers, imports)
            continue
        if node.type == "export_statement":
            node = child(node, "declaration")
            if node:
                exported.add(text(child(node, "name")))
                exported.update(
                    text(child(v, "name"))
                    for v in node.named_children
                    if v.type == "variable_declarator"
                )
        if node and node.type == "function_declaration":
            functions[text(child(node, "name"))] = node
        if node and node.type == "lexical_declaration" and text(node).startswith("const "):
            _bind(node, clients, imports, functions)
    return helpers, exported, imports, functions, clients


def js_calls(path, symbol, root=None, seen=None, depth=0, entry=None):
    root = root or path.parent
    if seen is None:
        seen = set()
    if (path, symbol) in seen or depth > 8 or len(seen) >= 64:
        return
    seen.add((path, symbol))
    import tree_sitter_javascript as js
    import tree_sitter_typescript as ts
    from tree_sitter import Language, Parser

    language = ts.language_typescript() if path.suffix == ".ts" else js.language()
    tree = Parser(Language(language)).parse(path.read_bytes()).root_node
    if tree.has_error:
        return

    helpers, exported, imports, functions, clients = _declarations(tree, root, path)
    visited = set()

    if symbol not in functions or depth and symbol not in exported:
        return
    entry = entry or functions[symbol].start_point.row + 1

    def walk(name):
        if name in visited or name not in functions:
            return
        visited.add(name)
        scope = clients.copy()
        fn = functions[name]
        body = child(fn, "body")
        for stmt in body.named_children:
            if stmt.type == "lexical_declaration" and text(stmt).startswith("const "):
                _bind(stmt, scope, imports, functions)
                continue
            if (
                stmt.type not in ("expression_statement", "return_statement")
                or not stmt.named_children
            ):
                break
            call = stmt.named_children[0]
            if call.type == "await_expression":
                call = call.named_children[0]
            if call.type != "call_expression":
                break
            func = child(call, "function")
            if func.type == "identifier":
                called = text(func)
                if called in helpers:
                    if not re.search(
                        r"\b" + re.escape(called) + r"\b", text(child(fn, "parameters"))
                    ) and not re.search(
                        r"\b(?:let|const|var|function)\s+" + re.escape(called) + r"\b", text(body)
                    ):
                        target, original = helpers[called]
                        yield from js_calls(target, original, root, seen, depth + 1, entry)
                else:
                    yield from walk(called)
            if match := _send_operation(call, func, scope, imports):
                yield *match, call.start_point.row + 1, entry, path.relative_to(root).as_posix()
            if stmt.type == "return_statement":
                break

    yield from walk(symbol)
