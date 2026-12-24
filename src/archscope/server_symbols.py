"""Local JS/TS bindings for server analysis. Reads only the supplied syntax trees."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
from posixpath import dirname, join, normpath
from typing import Any

import tree_sitter_javascript as js
import tree_sitter_typescript as ts
from tree_sitter import Language, Node, Parser

FUNCTIONS = {"function_declaration", "function_expression", "method_definition", "arrow_function"}
EXTENSIONS = (".ts", ".js", ".tsx", ".jsx", ".cjs", ".mjs", ".mts", ".cts")
BLOCKS = {"statement_block", "catch_clause", "for_statement", "for_in_statement", "switch_body"}
ROUTES = {"get", "post", "put", "patch", "delete", "head", "options", "trace", "all"}
BRANCH = {
    "for_statement": "繰り返し",
    "for_in_statement": "繰り返し",
    "while_statement": "繰り返し",
    "do_statement": "繰り返し",
    "catch_clause": "例外",
    "switch_case": "分岐",
    "switch_default": "既定分岐",
}


def field(node, key):
    return node.child_by_field_name(key) if node else None


def text(node):
    return node.text.decode() if node and node.end_byte - node.start_byte <= 1024 else ""


def arguments(node):
    args = field(node, "arguments")
    return [n for n in args.named_children if n.type != "comment"] if args else []


def string(node):
    # No interpolation or interpretation of escapes.
    if (
        node
        and node.type in ("string", "template_string")
        and all(child.type in {"string_fragment", "comment"} for child in node.named_children)
    ):
        return text(node)[1:-1]
    return None


def property_name(node):
    return text(field(node, "property")) or string(field(node, "index")) or ""


def object_property(obj, key):
    if not obj:
        return
    for part in reversed(obj.named_children):
        if part.type == "spread_element":
            return
        if part.type == "shorthand_property_identifier" and text(part) == key:
            return part
        name = field(part, "key") or field(part, "name")
        if name and name.type == "computed_property_name":
            return
        if name and (string(name) or text(name)) == key:
            return part if part.type == "method_definition" else field(part, "value")


@dataclass(frozen=True, slots=True)
class Value:
    kind: str
    name: str = ""
    extra: str = ""
    module: Any = None
    node: Node | None = None
    env: str = ""


UNKNOWN = Value("unknown")


def names(pattern):
    if not pattern:
        return
    if pattern.type in {"identifier", "shorthand_property_identifier_pattern"}:
        yield text(pattern)
    elif pattern.type in {
        "pair_pattern",
        "assignment_pattern",
        "required_parameter",
        "optional_parameter",
    }:
        yield from names(
            field(pattern, "value") or field(pattern, "left") or field(pattern, "pattern")
        )
    elif pattern.type in {"object_pattern", "array_pattern", "rest_pattern", "formal_parameters"}:
        for c in pattern.named_children:
            yield from names(c)


def branch_for(node, child):
    if node.type in {"if_statement", "ternary_expression"}:
        if field(node, "consequence") == child:
            return "条件成立"
        if field(node, "alternative") == child:
            return "条件不成立"
    if (
        node.type == "binary_expression"
        and child == field(node, "right")
        and text(field(node, "operator")) in {"&&", "||", "??"}
    ):
        return "条件付き"
    return BRANCH.get(node.type, "")


class Module:
    """Index lexical bindings once; resolve values lazily across unique relative imports."""

    def __init__(self, file, tree, modules) -> None:
        self.file = file
        self.modules = modules
        self.root = tree.root_node
        self.bindings: dict[tuple[int, str], tuple[Any, str]] = {}
        self.exports: dict[str, Any] = {}
        self.calls: list[tuple[Node, int, str]] = []
        self.values: dict[int, Value] = {}
        self._writes: list[Node] = []
        self._objects: list[Node] = []
        self.modified: set[int] = set()
        self._visit(self.root, self.root, 0, "", 0)
        for target in self._writes:
            key = self._find(target, text(target))
            if key:
                self.bindings[key] = (UNKNOWN, "")

    def mark_mutations(self):
        # Resolve through aliases and imports only after every module was indexed.
        for obj in self._objects:
            ref = self.value(obj)
            if ref.kind == "object":
                ref.module.modified.add(ref.node.id)

    def _define(self, scope, name, value, prop=""):
        if not name:
            return
        key = (scope.id, name)
        self.bindings[key] = (UNKNOWN, "") if key in self.bindings else (value, prop)

    def _export(self, name, expr):
        if name:
            self.exports[name] = UNKNOWN if name in self.exports else expr

    def _imports(self, node):
        path = string(field(node, "source"))
        if not path or text(node).startswith("import type "):
            return
        for clause in node.named_children:
            if clause.type != "import_clause":
                continue
            for item in clause.named_children:
                if item.type == "identifier":
                    self._define(self.root, text(item), Value("import", path, "default"))
                elif item.type == "namespace_import":
                    self._define(
                        self.root, text(item.named_children[-1]), Value("import", path, "*")
                    )
                elif item.type == "named_imports":
                    for spec in item.named_children:
                        if spec.type != "import_specifier" or text(spec).startswith("type "):
                            continue
                        symbol = text(field(spec, "name"))
                        alias = text(field(spec, "alias")) or symbol
                        self._define(self.root, alias, Value("import", path, symbol))

    def _exports(self, node):
        declaration = field(node, "declaration")
        if declaration:
            if any(c.type == "default" for c in node.children):
                self._export("default", declaration)
            elif declaration.type == "function_declaration":
                name = field(declaration, "name")
                self._export(text(name), name)
            else:
                for child in declaration.named_children:
                    name = field(child, "name")
                    self._export(text(name), name)
        elif value := field(node, "value"):
            self._export("default", value)
        else:
            path = string(field(node, "source"))
            for group in node.named_children:
                if group.type != "export_clause":
                    continue
                for spec in group.named_children:
                    sym = field(spec, "name")
                    alias = text(field(spec, "alias")) or text(sym)
                    self._export(alias, Value("import", path, text(sym)) if path else sym)

    def _visit(self, node, scope, owner, branch, depth):
        if depth > 160:
            raise ValueError("syntax depth")
        kind = node.type
        if kind == "import_statement":
            self._imports(node)
            return
        if kind == "export_statement":
            self._exports(node)
        if kind == "variable_declarator":
            pattern = field(node, "name")
            value = field(node, "value")
            if node.parent.type == "variable_declaration":  # var has function scope
                while scope.type not in FUNCTIONS and scope.parent:
                    scope = scope.parent
            if pattern and pattern.type == "identifier":
                self._define(scope, text(pattern), value)
            elif pattern and pattern.type == "object_pattern":
                for item in pattern.named_children:
                    key = text(field(item, "key")) or text(item)
                    for name in names(item):
                        self._define(scope, name, value, key)
            else:
                for name in names(pattern):
                    self._define(scope, name, UNKNOWN)
        if kind in {
            "assignment_expression",
            "augmented_assignment_expression",
            "update_expression",
        } or (kind == "unary_expression" and text(field(node, "operator")) == "delete"):
            left = field(node, "left") or field(node, "argument")
            if left and left.type == "identifier":
                self._writes.append(left)
            elif left and left.type in {"member_expression", "subscript_expression"}:
                self._objects.append(field(left, "object"))
            if not owner and left and left.type == "member_expression":
                parent = text(field(left, "object"))
                if text(left) == "module.exports":
                    self._export("default", field(node, "right"))
                elif parent in {"exports", "module.exports"}:
                    self._export(property_name(left), field(node, "right"))
        if kind in FUNCTIONS:
            if kind == "function_declaration":
                self._define(scope, text(field(node, "name")), node)
            scope = node
            owner = node.id
            branch = ""
            if kind == "function_expression":
                self._define(scope, text(field(node, "name")), node)
            for name in names(field(node, "parameters") or field(node, "parameter")):
                self._define(scope, name, UNKNOWN)
        elif kind in BLOCKS:
            scope = node
            for name in names(field(node, "parameter")):
                self._define(scope, name, UNKNOWN)
        condition = (
            field(node, "condition") if kind in {"if_statement", "ternary_expression"} else None
        )
        literal = text(condition).strip("() \t\n")
        skipped = (
            field(node, "consequence" if literal == "false" else "alternative")
            if literal in {"true", "false"}
            else None
        )
        for child in node.named_children:
            if child == skipped:
                continue
            self._visit(child, scope, owner, branch_for(node, child) or branch, depth + 1)
            if kind == "statement_block" and child.type in {
                "return_statement",
                "throw_statement",
                "break_statement",
                "continue_statement",
            }:
                break
        if kind == "call_expression":
            self.calls.append((node, owner, branch))

    def _find(self, node, name):
        while node:
            key = (node.id, name)
            if key in self.bindings:
                return key
            node = node.parent
        return None

    def _exported(self, key, depth):
        if depth > 40:
            return UNKNOWN
        if key in self.exports:
            return self.value(self.exports[key], depth + 1)
        if key != "default" and "default" in self.exports:
            default = self.value(self.exports["default"], depth + 1)
            if default.kind == "object":
                return self.member(default, key, depth + 1)
        return UNKNOWN

    def _import(self, path, key, depth):
        if not path or depth > 40:
            return UNKNOWN
        if not path.startswith("."):
            return Value("package", path, "" if key in {"default", "*"} else key)
        local = normpath(join(dirname(self.file), path))
        if local.startswith(("../", "/")) or "\\" in local:
            return UNKNOWN
        candidates = (
            [local]
            if local in self.modules
            else [
                name
                for start in (local, join(local, "index"))
                for suffix in EXTENSIONS
                if (name := start + suffix) in self.modules
            ]
        )
        if not candidates and local.endswith(".js") and local[:-3] + ".ts" in self.modules:
            candidates = [local[:-3] + ".ts"]
        if len(candidates) != 1:
            return UNKNOWN
        module = self.modules[candidates[0]]
        if module is None:
            return UNKNOWN
        if key == "*" or (key == "default" and key not in module.exports):
            return Value("namespace", module=module)
        return module._exported(key, depth + 1)

    def member(self, base, key, depth=0):
        if not key or depth > 40:
            return UNKNOWN
        if base.kind == "package":
            return Value("package", base.name, ".".join(filter(None, [base.extra, key])))
        if base.kind == "namespace":
            return base.module._exported(key, depth + 1)
        if base.kind == "object" and base.node.id not in base.module.modified:
            return base.module.value(object_property(base.node, key), depth + 1)
        if base.kind == "process" and key == "env":
            return Value("environment")
        if base.kind == "environment":
            return Value("env", key)
        if base.kind == "sdk" and base.extra == "v2":
            return Value("sdk_method", base.name, key)
        return UNKNOWN

    def value(self, node, depth=0) -> Value:
        if node is None or depth > 40:
            return UNKNOWN
        if isinstance(node, Value):
            return self._import(node.name, node.extra, depth) if node.kind == "import" else node
        if node.id not in self.values:
            self.values[node.id] = UNKNOWN
            self.values[node.id] = self._value(node, depth + 1)
        return self.values[node.id]

    def _value(self, node, depth):
        typ = node.type
        if typ in {"identifier", "shorthand_property_identifier"}:
            name = text(node)
            if key := self._find(node, name):
                expr, attr = self.bindings[key]
                val = self.value(expr, depth)
                return self.member(val, attr, depth) if attr else val
            if name in {"process", "require", "Number", "parseInt"}:
                return Value(name)
        if typ in FUNCTIONS or typ == "object":
            parent = node.parent
            name = field(node, "name") or field(parent, "name") or field(parent, "key")
            if parent and parent.type == "assignment_expression":
                name = field(field(parent, "left"), "property")
            return Value(
                "object" if typ == "object" else "function", text(name), module=self, node=node
            )
        if typ in ("string", "number", "template_string"):
            literal = text(node) if typ == "number" else string(node)
            if literal is not None:
                return Value("literal", literal, "number" if typ == "number" else "")
        if (
            typ
            in {
                "await_expression",
                "parenthesized_expression",
                "as_expression",
                "satisfies_expression",
                "non_null_expression",
            }
            and node.named_children
        ):
            return self.value(node.named_children[0], depth)
        if typ in {"member_expression", "subscript_expression"}:
            obj = self.value(field(node, "object"), depth)
            return self.member(obj, property_name(node), depth)
        if typ == "binary_expression" and text(field(node, "operator")) == "+":
            a = self.value(field(node, "left"), depth)
            b = self.value(field(node, "right"), depth)
            if a.kind == b.kind == "literal" and len(a.name) + len(b.name) <= 1024:
                if a.extra == b.extra == "number":
                    if (
                        a.name.isdecimal()
                        and b.name.isdecimal()
                        and max(len(a.name), len(b.name)) <= 12
                    ):
                        return Value("literal", str(int(a.name) + int(b.name)), "number")
                    return UNKNOWN
                return Value("literal", a.name + b.name)
        if typ == "binary_expression" and text(field(node, "operator")) in {"||", "??"}:
            a = self.value(field(node, "left"), depth)
            b = self.value(field(node, "right"), depth)
            if a.kind == "env" and b.kind == "literal":
                return Value("port", b.name, env=a.name)
        if typ in {"new_expression", "call_expression"}:
            from .server_operations import factory

            fn = field(node, "function") or field(node, "constructor")
            args = arguments(node)
            call = self.value(fn, depth)
            if call.kind in {"Number", "parseInt"} and args:
                arg = self.value(args[0], depth)
                if arg.kind == "literal" and arg.name.isdecimal():
                    return Value("literal", arg.name, "number")
                return arg if arg.kind in {"env", "port"} else UNKNOWN
            if call.kind == "require" and len(args) == 1:
                return self._import(string(args[0]), "default", depth)
            if call.kind == "package":
                if call.name == "express" and call.extra in {"", "default", "Router"}:
                    return Value(
                        "router" if call.extra == "Router" else "app", module=self, node=node
                    )
                if (
                    call.name in {"http", "https", "node:http", "node:https"}
                    and call.extra == "createServer"
                    and args
                ):
                    app = self.value(args[-1], depth)
                    return app if app.kind == "app" else UNKNOWN
            method = property_name(fn)
            obj = self.value(field(fn, "object"), depth) if method else UNKNOWN
            if obj.kind in {"app", "router"} and method in ROUTES | {"use", "listen", "route"}:
                return obj
            return factory(self, node, call, obj, method, args, depth)
        return UNKNOWN


@lru_cache(maxsize=3)
def _language(ext):
    return Language(
        ts.language_tsx()
        if ext == "tsx"
        else ts.language_typescript()
        if ext == "ts"
        else js.language()
    )


_MAX_NODES = 500000
_MAX_FILE_NODES = 100000


def parse_modules(files, errors, module_type=Module, extensions=EXTENSIONS):
    """Keep failed files in the import index to avoid resolving a different namesake."""
    modules = {}
    parsers = {}
    budget = _MAX_NODES
    for file, source in sorted(files.items()):
        ext = PurePosixPath(file).suffix.lower()
        if ext not in extensions:
            continue
        try:
            if budget <= 0:
                raise ValueError("syntax budget")
            syntax = "tsx" if ext == ".tsx" else "ts" if ext in (".ts", ".mts", ".cts") else "js"
            if syntax not in parsers:
                parsers[syntax] = Parser(_language(syntax))
            tree = parsers[syntax].parse(source.encode())
            if tree.root_node.has_error or tree.root_node.descendant_count > min(
                budget, _MAX_FILE_NODES
            ):
                raise ValueError("syntax")
            budget -= tree.root_node.descendant_count
            modules[file] = module_type(file, tree, modules)
        except (ValueError, RecursionError):
            errors.add(file)
            modules[file] = None
    for file, module in modules.items():
        if module is None:
            continue
        try:
            module.mark_mutations()
        except (ValueError, RecursionError):
            errors.add(file)
            modules[file] = None
    for module in modules.values():
        if module is not None:
            module.values.clear()
    return modules
