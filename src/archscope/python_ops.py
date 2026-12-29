"""Local SDK call recognizers. Only follow statically bound names."""

import ast
import re
from collections import Counter
from functools import partial

from .js_ops import js_calls
from .php_ops import php_calls
from .sdk_operations import OPS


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


def _follow_python(path, seen, depth, entry, module, member):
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


def _resolve_method(owner, method, classes, funcs):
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


def _resolve_value(x, *, values, classes, local, imports):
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
        if x.func.attr == "Table" and _resolve_value(
            obj, values=values, classes=classes, local=local, imports=imports
        ) == ("resource", "dynamodb"):
            key = _resolve_value(arg, values=values, classes=classes, local=local, imports=imports)
            if key and key[0] == "env":
                return ("table", key[1])
    return None


def _python_operation(x, resolve):
    op = OPS[x.func.attr]
    receiver = resolve(x.func.value)
    key = None
    if receiver == ("client", op[0]):
        key = next((resolve(k.value) for k in x.keywords if k.arg == op[2]), None)
    elif receiver and receiver[0] == "table" and op[0] == "dynamodb":
        key = ("env", receiver[1])
    if key and key[0] == "env":
        return key[1], op
    return None


def _python_bindings(tree, bindings):
    direct = {
        a.asname or a.name: (n.module, a.name)
        for n in tree.body
        if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module
        for a in n.names
        if bindings[a.asname or a.name] == 1
    }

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

    return direct, imports, funcs, classes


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
    direct, imports, funcs, classes = _python_bindings(tree, bindings)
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

        resolve = partial(
            _resolve_value, values=values, classes=classes, local=local, imports=imports
        )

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
                        yield from _follow_python(path, seen, depth, entry, *direct[x.func.id])
                    else:
                        yield from trace(x.func.id)
                elif (
                    isinstance(x.func, ast.Attribute)
                    and isinstance(x.func.value, ast.Name)
                    and x.func.value.id in imports
                    and x.func.value.id not in local
                    and x.func.value.id not in values
                ):
                    yield from _follow_python(
                        path, seen, depth, entry, imports[x.func.value.id], x.func.attr
                    )
                elif (
                    isinstance(x.func, ast.Attribute)
                    and (target := resolve(x.func.value))
                    and target[0] == "instance"
                ):
                    member = _resolve_method(target[1], x.func.attr, classes, funcs)
                    if member:
                        yield from trace(member, target[1])
                elif (
                    isinstance(x.func, ast.Attribute)
                    and x.func.attr in OPS
                    and (match := _python_operation(x, resolve))
                ):
                    yield *match, stmt.lineno, entry, path.name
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
