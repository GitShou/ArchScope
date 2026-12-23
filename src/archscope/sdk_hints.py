"""Reviewable SDK method shapes. Never pass user identifiers or arguments to a model."""

import re

import tree_sitter_javascript as js
import tree_sitter_php as php
import tree_sitter_typescript as ts
from tree_sitter import Language, Parser

from .python_ops import OPS


def inspect_calls(raw, ext, symbol):
    language = {".js": js.language, ".ts": ts.language_typescript, ".php": php.language_php}[ext]
    root = Parser(Language(language())).parse(raw).root_node
    if root.has_error:
        return

    def name(node, field):
        part = node.child_by_field_name(field)
        return part.text.decode() if part else ""

    roots = []
    nested = {
        "function_definition",
        "function_declaration",
        "function_expression",
        "anonymous_function",
        "arrow_function",
        "method_definition",
        "class_declaration",
    }
    for child in root.named_children:
        if child.type == "export_statement":
            child = child.child_by_field_name("declaration")
            if child is None:
                continue
        if (
            child.type in {"function_definition", "function_declaration"}
            and name(child, "name") == symbol
        ):
            roots.append(child)
        if child.type == "lexical_declaration":
            for part in child.named_children:
                v = part.child_by_field_name("value")
                if (
                    name(part, "name") == symbol
                    and v
                    and v.type in {"arrow_function", "function_expression"}
                ):
                    roots.append(v)
        if (
            child.type == "return_statement"
            and symbol == "<closure>"
            and child.named_children
            and child.named_children[0].type == "anonymous_function"
        ):
            roots.append(child.named_children[0])
    if len(roots) != 1:
        return
    todo = list(reversed(roots[0].named_children))
    while todo:
        n = todo.pop()
        if n.type in nested:
            continue
        todo.extend(reversed(n.named_children))
        if n.type == "member_call_expression":
            method = name(n, "name")
        elif n.type == "call_expression":
            fn = n.child_by_field_name("function")
            if not fn or fn.type != "member_expression":
                continue
            method = name(fn, "property")
        else:
            continue
        args = n.child_by_field_name("arguments")
        if not args or not args.named_children:
            continue
        params = args
        command = False
        if method == "send" and ext != ".php":
            expr = args.named_children[0]
            if expr.type != "new_expression":
                continue
            ctor = name(expr, "constructor")
            if not ctor.endswith("Command"):
                continue
            method = ctor.removesuffix("Command")
            params = expr.child_by_field_name("arguments")
            command = True
            if not params:
                continue
        for op in OPS.values():
            if method != (op[1] if command else op[1][0].lower() + op[1][1:]):
                continue
            explicit = False
            for param in params.named_children:
                if param.type == "argument" and param.named_children:
                    param = param.named_children[0]
                if param.type not in {"object", "array_creation_expression"}:
                    continue
                for pair in param.named_children:
                    if (
                        pair.type in {"pair", "array_element_initializer"}
                        and len(pair.named_children) == 2
                    ):
                        k = pair.named_children[0].text.decode().strip("'\"")
                        explicit |= k == op[2]
            yield (
                op,
                n.start_point.row + 1,
                n.start_point.column,
                {
                    "operation": op[1],
                    "arguments": len(params.named_children),
                    "explicit_destination": explicit,
                },
            )


def nonpython(base, handler):
    import hashlib

    match = re.fullmatch(r"([A-Za-z_]\w*)\.([A-Za-z_]\w*)", handler)
    if not match:
        return
    paths = [base / (match[1] + ext) for ext in (".js", ".ts", ".php", ".py")]
    files = [p for p in paths if p.is_file()]
    if len(files) != 1 or files[0].suffix == ".py":
        return
    path = files[0]
    if (
        path.is_symlink()
        or not path.resolve().is_relative_to(base)
        or path.stat().st_size > 1024**2
    ):
        return
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    symbol = "<closure>" if handler == path.name else match[2]
    for op, line, col, _ in inspect_calls(raw, path.suffix, symbol):
        yield op, path.name, line, digest, col
