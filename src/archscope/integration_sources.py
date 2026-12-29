"""Small, cacheable application selectors. Keep names, arguments and URLs out of the graph."""

import ast
import hashlib
import re
from pathlib import PurePosixPath

from .endpoint_patterns import DB, HTTP


def token(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _uses(body):
    """Only direct module/function expressions with no nested local bindings."""
    pending = list(body)
    while pending:
        node = pending.pop()
        if isinstance(
            node,
            (
                ast.ClassDef,
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.Lambda,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
            ),
        ):
            continue
        if isinstance(node, (ast.Call, ast.Subscript)):
            yield node
        pending.extend(ast.iter_child_nodes(node))


def _environment_key(node):
    if isinstance(node, ast.Call) and node.args:
        lookup, key = node.func, node.args[0]
        if not isinstance(lookup, ast.Attribute):
            return None
        owner = lookup.value
        if lookup.attr == "get":
            if not isinstance(owner, ast.Attribute) or owner.attr != "environ":
                return None
            owner = owner.value
        elif lookup.attr != "getenv":
            return None
    elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        lookup, key = node.value, node.slice
        if not isinstance(lookup, ast.Attribute) or lookup.attr != "environ":
            return None
        owner = lookup.value
    else:
        return None
    if (
        isinstance(owner, ast.Name)
        and owner.id == "os"
        and isinstance(key, ast.Constant)
        and isinstance(key.value, str)
        and re.fullmatch(r"[A-Za-z_]\w{0,127}", key.value)
    ):
        return token(key.value)
    return None


def _python(text):
    from .python_ops import _scope_bindings

    try:
        tree = ast.parse(text)
    except (SyntaxError, RecursionError, ValueError):
        return {}
    bindings = _scope_bindings(tree)
    if "*" in bindings:
        return {}
    modules = {
        alias.name
        for stmt in tree.body
        if isinstance(stmt, ast.Import)
        for alias in stmt.names
        if not alias.asname and bindings[alias.name] == 1
    }
    imports = {
        alias.asname or alias.name: token(stmt.module + "." + alias.name)
        for stmt in tree.body
        if isinstance(stmt, ast.ImportFrom) and stmt.module and not stmt.level
        for alias in stmt.names
        if bindings[alias.asname or alias.name] == 1
    }
    functions = {}
    wrappers = {}
    calls = {}
    env = {}

    def uses(body, hidden, scope=""):
        for action in _uses(body):
            if (
                isinstance(action, ast.Call)
                and isinstance(action.func, ast.Name)
                and action.func.id in imports
                and action.func.id not in hidden
            ):
                calls[imports[action.func.id]] = action.lineno
            if "os" in modules and "os" not in hidden and (key := _environment_key(action)):
                env.setdefault(scope, {})[key] = action.lineno

    uses(tree.body, set())
    for function in tree.body:
        if (
            not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
            or bindings[function.name] != 1
            or function.decorator_list
        ):
            continue
        symbol = token(function.name)
        functions[symbol] = function.lineno
        hidden = {a.arg for a in ast.iter_child_nodes(function.args) if isinstance(a, ast.arg)}
        hidden.update(_scope_bindings(function))
        uses(function.body, hidden, symbol)
        for action in function.body:
            if isinstance(action, (ast.Return, ast.Expr)) and isinstance(action.value, ast.Call):
                func = action.value.func
                if (
                    isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Name)
                    and func.value.id in modules
                    and func.value.id not in hidden
                ):
                    method = func.value.id + "." + func.attr
                    if HTTP.fullmatch(method) or DB.fullmatch(method):
                        wrappers[function.name] = action.lineno
    if not (env or calls or wrappers or functions):
        return {}
    return {"functions": functions, "wrappers": wrappers, "calls": calls, "env": env}


def _js_export(function):
    parent = function.parent
    if function.type == "function_declaration" and parent.type == "export_statement":
        name = function.child_by_field_name("name")
        if name and parent.parent.type == "program":
            return token(name.text.decode())
    if function.type in {"function_expression", "arrow_function"}:
        if (
            parent.type == "assignment_expression"
            and parent.parent.type == "expression_statement"
            and parent.parent.parent.type == "program"
            and (lhs := parent.child_by_field_name("left"))
            and (match := re.fullmatch(rb"(?:module\.)?exports\.([A-Za-z_]\w*)", lhs.text))
        ):
            return token(match[1].decode())
        if (
            parent.type == "variable_declarator"
            and parent.parent.parent.type == "export_statement"
            and (name := parent.child_by_field_name("name"))
            and name.type == "identifier"
        ):
            return token(name.text.decode())
    return None


def _web(ext, name, text):
    import tree_sitter_javascript as js
    import tree_sitter_php as php
    import tree_sitter_typescript as ts
    from tree_sitter import Language, Parser

    language = {".php": php.language_php, ".js": js.language, ".ts": ts.language_typescript}[ext]
    root = Parser(Language(language())).parse(text.encode()).root_node
    if root.has_error:
        return {}
    facts = {}
    todo = [(root, "")]
    while todo:
        n, scope = todo.pop()
        if ext != ".php" and n.type in {
            "function_declaration",
            "function_expression",
            "arrow_function",
            "method_definition",
        }:
            scope = _js_export(n)
            if scope:
                facts.setdefault("functions", {})[scope] = n.start_point.row + 1
                parameters = n.child_by_field_name("parameters") or n.child_by_field_name(
                    "parameter"
                )
                if parameters and re.search(rb"\bprocess\b", parameters.text):
                    scope = None
        todo.extend((child, scope) for child in n.named_children)
        if n.type == "class_declaration" and (cls := n.child_by_field_name("name")):
            pair = (name, cls.text.decode())
            if pair == ("class-wpdb.php", "wpdb"):
                facts.update(framework="WordPress", line=n.start_point.row + 1)
            elif pair == ("mysqli_native_moodle_database.php", "mysqli_native_moodle_database"):
                facts.update(framework="Moodle", line=n.start_point.row + 1)
        if scope is None or n.end_byte - n.start_byte > 256:
            continue
        if (
            n.type == "assignment_expression"
            and name == "config.php"
            and re.match(rb"\$CFG\s*->\s*dbhost\s*=", n.text)
        ):
            facts.update(framework="Moodle", line=n.start_point.row + 1)
        if (
            n.type == "function_call_expression"
            and name == "wp-config.php"
            and re.match(rb"""define\s*\(\s*['"]DB_HOST['"]\s*,""", n.text)
        ):
            facts.update(framework="WordPress", line=n.start_point.row + 1)
        if n.type not in {"function_call_expression", "subscript_expression", "member_expression"}:
            continue
        match = re.fullmatch(
            rb"""(?:getenv\(\s*['"]|\$_ENV\[\s*['"])([A-Za-z_]\w*)['"]\s*[\])]"""
            if ext == ".php"
            else rb"process\.env\.([A-Za-z_]\w*)",
            n.text,
        )
        if match:
            facts.setdefault("env", {}).setdefault(scope, {})[token(match[1].decode())] = (
                n.start_point.row + 1
            )
    return facts


def application_signals(rel, text):
    path = PurePosixPath(rel)
    ext = path.suffix.lower()
    if ext == ".py" and re.search(r"\b(?:def|from|environ|getenv)\b", text):
        facts = _python(text)
        if facts.get("wrappers"):
            module = ".".join(path.with_suffix("").parts)
            facts["wrappers"] = {
                token(module + "." + fn): line for fn, line in facts["wrappers"].items()
            }
        return facts
    if ext in {".js", ".ts", ".php"} and (
        path.name
        in {"class-wpdb.php", "mysqli_native_moodle_database.php", "config.php", "wp-config.php"}
        or any(marker in text for marker in ("process.env", "getenv(", "$_ENV"))
        or (ext != ".php" and re.search(r"\b(?:export\s+|exports\.)", text))
    ):
        return _web(ext, path.name, text)
    return {}


_BUILD = re.compile(
    r"\s*docker\s+build\s+(?:-t\s+|--tag[=\s]+)([\w./:-]+)\s+(\.|(?:\./)?[\w/-]+)\s*"
)
_DIRECTORY_CHANGE = re.compile(
    r"(?:^|[;&|({])\s*(?:(?:if|then|else|do|builtin|command)\s+)*"
    r"(?:cd|chdir|pushd|popd|sl|(?:set|push|pop)-location)(?=$|[\s;&|)}])",
    re.IGNORECASE,
)


def docker_builds(rel, text):
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        # Shell branches and the launch directory cannot be reconstructed here.
        # Never attribute a subsequent build to the initial Dockerfile by default.
        if _DIRECTORY_CHANGE.search(line):
            return
        match = _BUILD.fullmatch(line)
        if match and not match[2].startswith("/"):
            target = PurePosixPath(rel).parent / match[2] / "Dockerfile"
            yield str(target), {"image": token(match[1]), "template": rel, "line": number}
