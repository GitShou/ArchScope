"""Follow local PHP page/controller calls to a declared table, without loading PHP."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from tree_sitter import Language, Parser
from tree_sitter_php import language_php

from .server_symbols import field, text

_DDL = re.compile(
    r"""--[^\n]*|\#[^\n]*|/\*.*?(?:\*/|\Z)|'(?:''|\\.|[^'\\])*(?:'|\Z)|"(?:\\.|[^"\\])*(?:"|\Z)"""
    r"|^[ \t]*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]{0,63})\s*\(",
    re.IGNORECASE | re.ASCII | re.MULTILINE | re.DOTALL,
)
_METHODS = {
    "select": ("SELECT", 1),
    "getRow": ("SELECT", 1),
    "getCol": ("SELECT", 1),
    "update": ("UPDATE", 0),
    "insert": ("INSERT", 0),
    "delete": ("DELETE", 0),
}
_BRANCHES = {
    "if_statement": "if",
    "else_clause": "else",
    "foreach_statement": "foreach",
    "for_statement": "for",
    "case_statement": "case",
    "while_statement": "while",
}


def _arguments(n):
    args = field(n, "arguments")
    if args:
        for a in args.named_children:
            if a.type == "argument":
                yield text(a.named_children[0]) if a.named_child_count == 1 else ""


def _events(body):
    """Visit only this callable's executable body. Ignore comments and nested scopes."""
    pending = [(body, "", body)]
    while pending:
        n, branch, scope = pending.pop()
        if n.type in {
            "class_declaration",
            "function_definition",
            "anonymous_function",
            "arrow_function",
        }:
            continue
        if n.type in {"if_statement", "while_statement"}:
            truth = text(field(n, "condition")).strip("() \t\n").lower()
            if truth in {"false", "true"}:
                part = field(n, "body" if truth == "true" else "alternative")
                if part:
                    pending.append((part, branch, scope))
                continue
        if n.type in {
            "assignment_expression",
            "reference_assignment_expression",
            "augmented_assignment_expression",
            "member_call_expression",
            "scoped_call_expression",
        }:
            yield n, branch, scope
        children = []
        for c in n.named_children:
            children.append((c, _BRANCHES.get(n.type, branch), c if n.type in _BRANCHES else scope))
            if c.type in {"return_statement", "throw_expression", "exit_statement"} or (
                c.type == "expression_statement"
                and any(child.type == "throw_expression" for child in c.named_children)
            ):
                break
        pending.extend(reversed(children))


@dataclass
class Method:
    file: str
    line: int
    label: str
    params: list
    calls: list


def _method(file, decl, label):
    params = field(decl, "parameters")
    names = (
        [text(field(p, "name")) for p in params.named_children if p.type != "comment"]
        if params
        else []
    )
    calls = []
    values = {}

    def bound(name, offset):
        if name not in values:
            return name
        value, end = values[name]
        return value if offset < end else ""

    for n, branch, scope in _events(field(decl, "body") or decl):
        if n.type.endswith("assignment_expression"):
            dest, source = field(n, "left"), field(n, "right")
            if dest.type != "variable_name":
                continue
            var = text(dest)
            value = ""
            if var not in values and n.type != "augmented_assignment_expression":
                if (
                    source.type == "object_creation_expression"
                    and source.named_children[0].type == "name"
                ):
                    value = text(source.named_children[0])
                elif (
                    source.type == "scoped_call_expression"
                    and text(field(source, "name")) == "getSingletonInstance"
                    and not list(_arguments(source))
                ):
                    value = "@" + text(field(source, "scope"))
                elif source.type in {"string", "encapsed_string"}:
                    value = text(source)
            values[var] = value, scope.end_byte
        elif field(n, "name") and field(n, "name").type == "name":
            obj = text(field(n, "object") or field(n, "scope"))
            name = text(field(n, "name"))
            if name != "getSingletonInstance" and obj and name:
                args = [bound(v, n.start_byte) for v in _arguments(n)]
                calls.append((bound(obj, n.start_byte), name, args, n.start_point.row + 1, branch))
    return Method(file, decl.start_point.row + 1, label, names, calls)


class Pages:
    """Repository-local, unique declarations only. No guessed include paths or dynamic dispatch."""

    def __init__(self, definitions):
        self.definitions = definitions
        self.classes = {}
        self.scripts = []
        self.remaining = 32000

    def index(self, file, root):
        if root.has_error or any(
            n.type in {"namespace_definition", "namespace_use_declaration"}
            for n in root.named_children
        ):
            return
        for n in root.named_children:
            if n.type != "class_declaration":
                continue
            name = text(field(n, "name"))
            if name in self.classes:
                self.classes[name] = None
                continue
            base = next(
                (text(c.named_children[0]) for c in n.named_children if c.type == "base_clause"), ""
            )
            methods = {}
            for m in field(n, "body").named_children:
                if m.type == "method_declaration":
                    key = text(field(m, "name"))
                    methods[key] = None if key in methods else _method(file, m, name + "::" + key)
            self.classes[name] = (base, methods)
        script = _method(file, root, PurePosixPath(file).name)
        if script.calls:
            script.line = script.calls[0][3]
            self.scripts.append(script)

    def resolve(self, cls, name):
        for _ in range(12):
            entry = self.classes.get(cls)
            if not entry:
                return
            cls, methods = entry
            if name in methods:
                return methods[name]

    def access(self, cls, name, args):
        if name not in _METHODS or not self.resolve(cls, "getSingletonInstance"):
            return
        method = self.resolve(cls, name)
        op, pos = _METHODS[name]
        if (
            not method
            or len(method.params) <= pos
            or method.params[pos] not in {"$from", "$table"}
            or len(args) <= pos
        ):
            return
        literal = re.fullmatch(r"""(['"])([a-zA-Z_]\w{0,63})\1""", args[pos])
        if literal and (definition := self.definitions.get(literal[2])):
            return {"service": cls, "label": op, "table": literal[2], "definition": definition}

    def trace(
        self, method, cls, args, seen, reached, steps, caller=None, branch="", line=None, depth=0
    ):
        identity = (method.label, cls, tuple(args))
        if identity in seen or depth > 12 or self.remaining <= 0:
            return
        seen.add(identity)
        bindings = dict(zip(method.params, args, strict=False))
        index = len(steps)
        row = {
            "file": method.file,
            "line": method.line,
            "label": method.label,
            "kind": "function" if cls else "page",
            "branch": branch,
            "caller": caller,
            "call_line": line,
        }
        steps.append(row)
        for obj, name, actuals, site, condition in method.calls:
            self.remaining -= 1
            if self.remaining < 0 or len(steps) >= 256:
                self.remaining = 0
                break
            owner = bindings.get(obj, obj)
            if owner in {"$this", "self", "static"}:
                owner = cls
            if owner == "parent" and cls:
                owner = self.classes[method.label.split("::", 1)[0]][0]
            if owner.startswith("@"):
                if db := self.access(owner[1:], name, actuals):
                    steps.append(
                        {
                            **db,
                            "kind": "database",
                            "file": method.file,
                            "line": site,
                            "caller": index,
                            "branch": condition,
                        }
                    )
            elif target := self.resolve(owner, name):
                passed = [
                    bindings.get(a, a) if a in bindings or a in self.classes else ""
                    for a in actuals
                ]
                self.trace(
                    target, owner, passed, seen, reached, steps, index, condition, site, depth + 1
                )
        if len(steps) == index + 1:
            steps.pop()
        else:
            reached.add(method.label)

    def flows(self):
        reached = set()
        methods = [
            (name, m)
            for name, entry in self.classes.items()
            if entry
            for m in entry[1].values()
            if m
        ]
        # Unavailable base dispatchers and dynamic callbacks stay separate from the page.
        candidates = [("", m) for m in self.scripts]
        candidates.extend((c, m) for c, m in methods if m.label.endswith("::action"))
        candidates.extend(
            (c, m)
            for c, m in methods
            if any(o.startswith("@") and n in _METHODS for o, n, *_ in m.calls)
        )
        for cls, method in candidates:
            if not self.remaining:
                break
            if cls and method.label in reached:
                continue
            steps = []
            self.trace(method, cls, [], set(), reached, steps)
            if steps:
                yield steps


class PhpSources:
    def __init__(self):
        self.files = {}
        self.definitions = {}
        self.remaining = 8 * 1024**2
        self.limited = False

    def capture(self, file, ext, source):
        if ext == ".sql":
            offset, line = 0, 1
            for match in _DDL.finditer(source):
                if name := match[1]:
                    if len(self.definitions) >= 4096:
                        self.limited = True
                        return
                    line += source.count("\n", offset, match.start())
                    offset = match.start()
                    self.definitions[name] = (
                        None
                        if name in self.definitions
                        else {
                            "file": file,
                            "line": line,
                        }
                    )
        elif ext == ".php" and ("->" in source or re.search(r"\bclass\s", source, re.IGNORECASE)):
            self.remaining -= len(source.encode())
            if self.remaining < 0 or len(self.files) >= 512:
                self.limited = True
                self.files.clear()
            elif not self.limited:
                self.files[file] = source

    def finish(self):
        if not self.definitions or self.limited:
            return []
        pages = Pages(self.definitions)
        parser = Parser(Language(language_php()))
        for file, source in self.files.items():
            pages.index(file, parser.parse(source.encode()).root_node)
        flows = list(pages.flows())
        self.limited = pages.remaining <= 0
        return flows
