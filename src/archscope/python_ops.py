"""Local SDK call recognizers. Only follow statically bound names."""

import ast
import re
from collections import Counter

from .php_ops import php_calls

OPS = {
    "get_item": ("dynamodb", "GetItem", "TableName", "AWS::DynamoDB::Table", "read"),
    "put_item": ("dynamodb", "PutItem", "TableName", "AWS::DynamoDB::Table", "write"),
    "get_object": ("s3", "GetObject", "Bucket", "AWS::S3::Bucket", "read"),
    "put_object": ("s3", "PutObject", "Bucket", "AWS::S3::Bucket", "write"),
    "send_message": ("sqs", "SendMessage", "QueueUrl", "AWS::SQS::Queue", "publish"),
}


def calls(base, handler):
    if isinstance(handler, str) and re.fullmatch(r"[A-Za-z_]\w*\.php", handler):
        path = base / handler
        if (
            path.is_file()
            and path.resolve().is_relative_to(base)
            and path.stat().st_size <= 1024**2
        ):
            try:
                for key, op, line, start, file in php_calls(path, "<closure>"):
                    yield (
                        key,
                        op,
                        {"file": file, "handler_line": start, "operation_line": line},
                    )
            except (ValueError, RecursionError, UnicodeError):
                return
        return
    if not isinstance(handler, str) or not re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*", handler):
        return
    module, symbol = handler.split(".")
    files = [base / (module + ext) for ext in (".py", ".js", ".ts", ".php")]
    candidates = [p for p in files if p.is_file() and p.resolve().is_relative_to(base)]
    if len(candidates) != 1 or candidates[0].stat().st_size > 1024**2:
        return
    path = candidates[0]
    parser = (
        python_calls if path.suffix == ".py" else php_calls if path.suffix == ".php" else js_calls
    )
    try:
        for key, op, line, start, file in parser(path, symbol):
            yield key, op, {"file": file, "handler_line": start, "operation_line": line}
    except (SyntaxError, ValueError, RecursionError, UnicodeError):
        return


def _scope_bindings(tree: ast.Module | ast.ClassDef | ast.FunctionDef) -> Counter[str]:
    """Count possible bindings in this scope without entering nested bodies."""
    counts: Counter[str] = Counter()
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            counts[node.name] += 1
            pending.extend(node.decorator_list)
            if isinstance(node, ast.ClassDef):
                pending.extend(node.bases)
                pending.extend(node.keywords)
            else:
                pending.append(node.args)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            counts.update(alias.asname or alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            counts[node.id] += 1
        elif isinstance(node, ast.Lambda):
            pending.append(node.args)
        elif isinstance(node, ast.comprehension):
            # The loop target is local to the comprehension. Named expressions
            # in its filters or result, however, bind in the enclosing scope.
            pending.append(node.iter)
            pending.extend(node.ifs)
        else:
            if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
                counts[node.name] += 1
            if isinstance(node, ast.MatchMapping) and node.rest:
                counts[node.rest] += 1
            pending.extend(ast.iter_child_nodes(node))
    return counts


def python_calls(path, symbol, seen=None, depth=0, entry=None):
    if seen is None:
        seen = set()
    if depth > 8 or len(seen) >= 64 or (path, symbol) in seen:
        return
    seen.add((path, symbol))
    tree = ast.parse(path.read_bytes())
    bindings = _scope_bindings(tree)
    if "*" in bindings:
        return
    direct = {
        a.asname or a.name: (n.module, a.name)
        for n in tree.body
        if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module
        for a in n.names
        if bindings[a.asname or a.name] == 1
    }

    def follow(module, member):
        if module in {"boto3", "os"} or not module.isidentifier():
            return
        other = path.with_name(module + ".py")
        try:
            if (
                other.is_file()
                and other.resolve().parent == path.parent
                and not other.is_symlink()
                and other.stat().st_size <= 1024**2
            ):
                yield from python_calls(other, member, seen, depth + 1, entry)
        except (OSError, SyntaxError, UnicodeError, ValueError, RecursionError):
            return

    imports = {
        a.asname or a.name: a.name
        for n in tree.body
        if isinstance(n, ast.Import)
        for a in n.names
        if bindings[a.asname or a.name] == 1
    }
    funcs = {
        f.name: f for f in tree.body if isinstance(f, ast.FunctionDef) and bindings[f.name] == 1
    }
    classes = {
        n.name: n
        for n in tree.body
        if isinstance(n, ast.ClassDef)
        and bindings[n.name] == 1
        and not n.decorator_list
        and not n.keywords
    }

    def resolve_method(owner, method):
        visited_classes = set()
        while owner in classes and owner not in visited_classes:
            visited_classes.add(owner)
            klass = classes[owner]
            matches = [m for m in klass.body if isinstance(m, ast.FunctionDef) and m.name == method]
            count = _scope_bindings(klass)[method]
            if count:
                if count != 1 or not matches or matches[0].decorator_list:
                    return None
                method_key = owner + "." + method
                funcs[method_key] = matches[0]
                return method_key
            if len(klass.bases) != 1 or not isinstance(klass.bases[0], ast.Name):
                break
            owner = klass.bases[0].id
        return None

    if symbol not in funcs:
        return
    entry = entry or funcs[symbol].lineno
    visited = set()

    def trace(name, owner=None):
        if (name, owner) in visited or name not in funcs:
            return
        visited.add((name, owner))
        f = funcs[name]
        local = {n.arg for n in ast.iter_child_nodes(f.args) if isinstance(n, ast.arg)}
        local.update(_scope_bindings(f))
        values = {}
        if owner and f.args.args:
            values[f.args.args[0].arg] = ("instance", owner)

        def resolve(x):
            if (
                isinstance(x, ast.Call)
                and isinstance(x.func, ast.Name)
                and x.func.id in classes
                and x.func.id not in values
                and x.func.id not in local
            ):
                return ("instance", x.func.id)
            if isinstance(x, ast.Name):
                return values.get(x.id)
            if (
                isinstance(x, ast.Subscript)
                and isinstance(x.slice, ast.Constant)
                and isinstance(x.slice.value, str)
            ) and (
                isinstance(x.value, ast.Attribute)
                and x.value.attr == "environ"
                and isinstance(x.value.value, ast.Name)
                and x.value.value.id not in local
                and imports.get(x.value.value.id) == "os"
            ):
                return ("env", x.slice.value)
            if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and len(x.args) == 1:
                obj = x.func.value
                arg = x.args[0]
                if (
                    isinstance(obj, ast.Name)
                    and obj.id not in local
                    and imports.get(obj.id) == "boto3"
                    and isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                ):
                    return (x.func.attr, arg.value)
                if x.func.attr == "Table" and resolve(obj) == ("resource", "dynamodb"):
                    key = resolve(arg)
                    if key and key[0] == "env":
                        return ("table", key[1])
            return None

        for stmt in f.body:
            if not isinstance(stmt, (ast.Assign, ast.Expr, ast.Return)):
                break
            x = stmt.value
            # A named expression can replace a previously resolved client or
            # environment variable without going through the assignment below.
            if values and x:
                for child in ast.walk(x):
                    if isinstance(child, ast.NamedExpr) and isinstance(child.target, ast.Name):
                        values.pop(child.target.id, None)
            if isinstance(x, ast.Call):
                if (
                    isinstance(x.func, ast.Name)
                    and x.func.id not in values
                    and x.func.id not in local
                ):
                    if x.func.id in direct:
                        yield from follow(*direct[x.func.id])
                    else:
                        yield from trace(x.func.id)
                elif (
                    isinstance(x.func, ast.Attribute)
                    and isinstance(x.func.value, ast.Name)
                    and x.func.value.id in imports
                    and x.func.value.id not in local
                    and x.func.value.id not in values
                ):
                    yield from follow(imports[x.func.value.id], x.func.attr)
                elif (
                    isinstance(x.func, ast.Attribute)
                    and (target := resolve(x.func.value))
                    and target[0] == "instance"
                ):
                    member = resolve_method(target[1], x.func.attr)
                    if member:
                        yield from trace(member, target[1])
                elif isinstance(x.func, ast.Attribute) and x.func.attr in OPS:
                    op = OPS[x.func.attr]
                    receiver = resolve(x.func.value)
                    key = None
                    if receiver == ("client", op[0]):
                        key = next((resolve(k.value) for k in x.keywords if k.arg == op[2]), None)
                    elif receiver and receiver[0] == "table" and op[0] == "dynamodb":
                        key = ("env", receiver[1])
                    if key and key[0] == "env":
                        yield key[1], op, stmt.lineno, entry, path.name
            if isinstance(stmt, ast.Return):
                break
            if isinstance(stmt, ast.Assign):
                if (
                    len(stmt.targets) != 1
                    or not isinstance(stmt.targets[0], ast.Name)
                    or stmt.targets[0].id in imports
                ):
                    break
                values[stmt.targets[0].id] = resolve(x)

    yield from trace(symbol)


def js_calls(path, symbol, root=None, seen=None, depth=0, entry=None):
    from .local_imports import resolve_local

    root = root or path.parent
    if seen is None:
        seen = set()
    if (path, symbol) in seen or depth > 8 or len(seen) >= 64:
        return
    seen.add((path, symbol))
    helpers = {}
    exported = set()
    import tree_sitter_javascript as js
    import tree_sitter_typescript as ts
    from tree_sitter import Language, Parser

    language = ts.language_typescript() if path.suffix == ".ts" else js.language()
    tree = Parser(Language(language)).parse(path.read_bytes()).root_node
    if tree.has_error:
        return

    def text(node):
        return node.text.decode() if node else ""

    def child(node, key):
        return node.child_by_field_name(key) if node else None

    imports = {}
    functions = {}
    clients = {}

    def bind(decl, scope):
        for v in decl.named_children:
            name = text(child(v, "name"))
            expr = child(v, "value")
            if expr and expr.type == "new_expression":
                scope[name] = imports.get(text(child(expr, "constructor")))
            elif expr and expr.type == "arrow_function":
                functions[name] = expr

    for node in tree.named_children:
        if node.type == "import_statement":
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
                continue
            for clause in node.named_children:
                for group in clause.named_children:
                    for spec in group.named_children:
                        name = text(child(spec, "name"))
                        imports[text(child(spec, "alias")) or name] = (module.split("-")[-1], name)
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
            bind(node, clients)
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
                bind(stmt, scope)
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
            if text(child(func, "property")) == "send":
                receiver = scope.get(text(child(func, "object")))
                args = child(call, "arguments").named_children
                if receiver and len(args) == 1 and args[0].type == "new_expression":
                    cmd = imports.get(text(child(args[0], "constructor")))
                    params = child(args[0], "arguments")
                    for op in OPS.values():
                        service = op[0]
                        cl = {"s3": "S3", "sqs": "SQS", "dynamodb": "DynamoDB"}[service]
                        if receiver != (service, cl + "Client") or cmd != (
                            service,
                            op[1] + "Command",
                        ):
                            continue
                        if (
                            not params
                            or len(params.named_children) != 1
                            or params.named_children[0].type != "object"
                        ):
                            continue
                        fields = params.named_children[0].named_children
                        if any(x.type != "pair" for x in fields):
                            continue
                        keys = [
                            text(child(x, "value"))
                            for x in fields
                            if text(child(x, "key")) == op[2]
                        ]
                        if len(keys) == 1 and (
                            m := re.fullmatch(r"process\.env\.(\w+)!?", keys[0])
                        ):
                            yield (
                                m[1],
                                op,
                                call.start_point.row + 1,
                                entry,
                                path.relative_to(root).as_posix(),
                            )
            if stmt.type == "return_statement":
                break

    yield from walk(symbol)
