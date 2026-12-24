"""Trace web requests from Next pages without executing a module or retaining URLs."""

import posixpath
import re
from collections import defaultdict
from urllib.parse import urlsplit

from .integration_sources import token
from .server_symbols import (
    FUNCTIONS,
    UNKNOWN,
    Module,
    Value,
    arguments,
    field,
    object_property,
    parse_modules,
    property_name,
    text,
)

METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
_WEB = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_MAX_CALLS = 2048


def sanitize_path(path):
    """Only route templates, never credentials, hashes, query parameters or data payloads."""
    if not path or len(path) > 512 or not path.startswith("/") or "//" in path or "\\" in path:
        return ""
    parts = path.rstrip("/").split("/")[1:]
    if any(
        not re.fullmatch(r"[\w.~-]{1,64}|:\w{1,64}|\{\w{1,64}\}|\[\w{1,64}\]", p)
        or p in {".", ".."}
        or re.fullmatch(r"(?:[a-zA-Z0-9_-]{32,}|(?:ASIA|AKIA)[A-Z0-9]{16})", p)
        for p in parts
    ):
        return ""
    return path.rstrip("/") or "/"


def _destination(raw):
    if raw.startswith(":param/"):
        return sanitize_path(raw[6:].split("?")[0].split("#")[0]), "dynamic", None
    if not raw or raw.startswith("//"):
        return "", "unknown", None
    try:
        url = urlsplit(raw)
        if url.scheme and (
            url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
        ):
            return "", "unknown", None
        path = sanitize_path(url.path)
        if path and path != "/" and url.path.endswith("/"):
            path += "/"
        return path, token(url.hostname) if url.hostname else "", url.port
    except ValueError:
        return "", "unknown", None


def _route(file):
    """Return the Next route, including its dynamic segments, or None for ordinary components."""
    short = re.sub(r"^(?:src/)?", "", posixpath.splitext(file)[0])
    if short.startswith("app/") and short.endswith(("/page", "/route")):
        parts = short.split("/")[1:-1]
        return "/" + "/".join(p for p in parts if not p.startswith(("(", "@")))
    if short.startswith("pages/") and not short.startswith(("pages/_", "pages/api/")):
        return "/" + short[6:].removesuffix("/index") if short != "pages/index" else "/"
    return None


def _local(file, module, files):
    if module.startswith("@/"):
        bases = [module[2:], "src/" + module[2:]]
    elif module.startswith("."):
        bases = [posixpath.normpath(posixpath.join(posixpath.dirname(file), module))]
    else:
        return None
    paths = set()
    for base in bases:
        if base in files:
            paths.add(base)
        else:
            for stem in (base, base + "/index"):
                paths.update(stem + ext for ext in _WEB if stem + ext in files)
    return next(iter(paths)) if len(paths) == 1 else None


def _function(node):
    name = field(node, "name")
    parent = node.parent
    if parent.type == "variable_declarator":
        name = field(parent, "name")
    if name and name.type in {"identifier", "property_identifier"}:
        return text(name)
    if parent.type == "export_statement" and any(
        child.type == "default" for child in parent.children
    ):
        return "default"
    return None


def _row(file, line, kind, label):
    return {"file": file, "line": line, "kind": kind, "label": label}


def _option(module, node, key, default):
    if not node:
        return default
    config = module.value(node)
    if config.kind != "object" or config.node.id in config.module.modified:
        return None
    prop = object_property(config.node, key)
    if prop:
        literal = config.module.value(prop)
        return literal.name if literal.kind == "literal" else None
    # A later spread or computed property can replace an earlier static value.
    if any(
        n.type == "spread_element"
        or (field(n, "key") and field(n, "key").type == "computed_property_name")
        for n in config.node.named_children
    ):
        return None
    return default


class _ClientModule(Module):
    def __init__(self, file, tree, modules):
        self.functions = {}
        self.jsx = []
        self.callbacks = []
        self.react = False
        super().__init__(file, tree, modules)

    def mark_mutations(self):
        super().mark_mutations()
        for obj in self._objects:
            if property_name(obj) == "defaults":
                ref = self.value(field(obj, "object"))
                if ref.kind == "axios":
                    ref.module.modified.add(ref.node.id)

    def _visit(self, node, scope, owner, branch, depth):
        if node.type in FUNCTIONS:
            if name := _function(node):
                kind = (
                    "hook"
                    if name.startswith("use")
                    else "component"
                    if name[0].isupper()
                    else "function"
                )
                self.functions[node.id] = _row(
                    self.file, node.start_point.row + 1, kind, name[:100]
                )
            elif node.parent.type in {"arguments", "jsx_expression"}:
                self.callbacks.append((node.id, owner))
        elif node.type in {"jsx_self_closing_element", "jsx_opening_element"}:
            self.react = True
            self.jsx.append((field(node, "name"), owner))
        elif node.type == "import_statement" and text(field(node, "source"))[1:-1] == "react":
            self.react = True
        super()._visit(node, scope, owner, branch, depth)

    def _import(self, path, key, depth):
        if path and path.startswith("@/"):
            local = _local(self.file, path, self.modules)
            if not local:
                return UNKNOWN
            path = "./" + posixpath.relpath(local, posixpath.dirname(self.file) or ".")
        return super()._import(path, key, depth)

    def _value(self, node, depth):
        if node.type == "identifier" and text(node) == "fetch" and not self._find(node, "fetch"):
            return Value("fetch")
        if node.type == "call_expression":
            fn = field(node, "function")
            if property_name(fn) == "create":
                obj = self.value(field(fn, "object"), depth)
                if obj.kind == "package" and obj.name == "axios" and not obj.extra:
                    args = arguments(node)
                    base = _option(self, args[0] if args else None, "baseURL", "")
                    return Value(
                        "axios", base if base is not None else ":param", module=self, node=node
                    )
        return super()._value(node, depth)


def _url(module, node, variable=None, depth=0):
    if not node or depth >= 6 or node.end_byte - node.start_byte > 2048:
        return ""
    if (
        variable
        and variable[0]
        and node.type == "identifier"
        and module._find(node, text(node)) == variable[0]
    ):
        return variable[1]
    value = module.value(node)
    if value.kind == "literal":
        return value.name
    if node.type == "template_string" and "\\" not in text(node):
        parts = []
        for child in node.named_children:
            if child.type == "template_substitution":
                expr = next((n for n in child.named_children if n.type != "comment"), None)
                parts.append(_url(module, expr, variable, depth + 1) or ":param")
            else:
                parts.append(text(child))
        return "".join(parts)
    if node.type == "binary_expression" and text(field(node, "operator")) == "+":
        return "".join(
            _url(module, field(node, k), variable, depth + 1) or ":param" for k in ("left", "right")
        )
    return ""


def _method(module, options):
    value = (_option(module, options, "method", "GET") or "").upper()
    return value if value in METHODS else "?"


def _axios(module, fn, args, callee):
    url = args[0]
    extra = args[1] if len(args) > 1 else None
    key = property_name(fn)
    client = module.value(field(fn, "object")) if key else callee
    if client.kind != "axios" and not (
        client.kind == "package" and client.name == "axios" and not client.extra
    ):
        if callee.kind != "axios":
            return None
        client = callee
        key = ""
    base = client.name if client.kind == "axios" else ""
    if client.kind == "axios" and client.node.id in client.module.modified:
        base = ":param"
    if key in {"", "request"}:
        config = module.value(url)
        if config.kind == "object":
            if config.node.id in config.module.modified:
                return module, None, "?", None
            url = object_property(config.node, "url")
            module = config.module
            method = _method(module, config.node)
            base = _option(module, config.node, "baseURL", base)
            return module, url, method, base
        if key == "request":
            return module, None, "?", base
        method = _method(module, extra)
    elif key.upper() in METHODS and key.islower():
        method = key.upper()
        if method in {"POST", "PUT", "PATCH"}:
            extra = args[2] if len(args) > 2 else None
    else:
        return None
    return module, url, method, _option(module, extra, "baseURL", base)


def _target(module, url, base, variable=None):
    raw = _url(module, url, variable)
    if base is None:
        base = ":param"
    if base and raw and not raw.startswith(("http:", "https:", "//")):
        raw = base.rstrip("/") + "/" + raw.lstrip("/")
    path, origin, port = _destination(raw)
    return {"path": path, "origin": origin, "port": port}


def _reference(fn):
    return (fn.module.file, fn.node.id)


def _first_param(fn, array):
    param = field(fn.node, "parameter")
    if not param and (params := field(fn.node, "parameters")):
        param = next((n for n in params.named_children if n.type != "comment"), None)
    if param and param.type in {"required_parameter", "optional_parameter"}:
        param = field(param, "pattern")
    if array and param and param.type == "array_pattern":
        param = next((p for p in param.children if p.type not in {"[", "comment"}), None)
    if param and param.type == "identifier":
        return (fn.node.id, text(param))


class _Client:
    def __init__(self):
        self.pages = []
        self.entries = defaultdict(list)
        self.functions = {}
        self.parents = defaultdict(set)
        self.tech = set()
        self.http = []
        self.swr = []
        self.by_owner = defaultdict(list)
        self.issues = []

    def _page(self, module):
        file = module.file
        page = _route(file)
        if page is None:
            return
        self.tech.add("Next.js")
        row = _row(file, 1, "page", page)
        self.pages.append(row)
        self.entries[file, 0].append(row)
        exports = ["default"]
        if posixpath.splitext(file)[0].endswith("/route") and re.match(r"^(?:src/)?app/", file):
            exports = sorted(METHODS)
        elif re.match(r"^(?:src/)?pages/", file):
            exports.extend(("getServerSideProps", "getStaticProps"))
        for key in exports:
            fn = module._exported(key, 0)
            if fn.kind == "function":
                self.entries[_reference(fn)].append(row)
                if key == "default" and fn.module == module:
                    row["line"] = fn.node.start_point.row + 1

    def _link(self, caller, callee):
        if callee.kind == "function" and caller != _reference(callee):
            self.parents[_reference(callee)].add(caller)

    def index(self, module):
        file = module.file
        self._page(module)
        if module.react:
            self.tech.add("React")
        for owner, row in module.functions.items():
            self.functions[file, owner] = row
        for name, owner in module.jsx:
            self._link((file, owner), module.value(name))
        for callback, owner in module.callbacks:
            self.parents[file, callback].add((file, owner))
        for node, owner, _ in module.calls:
            caller = (file, owner)
            fn = field(node, "function")
            callee = module.value(fn)
            self._link(caller, callee)
            args = arguments(node)
            if not args:
                continue
            line = node.start_point.row + 1
            url = args[0]
            extra = args[1] if len(args) > 1 else None
            if (
                callee.kind == "package"
                and callee.name in {"swr", "swr/immutable", "swr/mutation"}
                and not callee.extra
            ):
                self.tech.add("SWR")
                if url.type in {"null", "false"}:
                    continue
                array = url.type == "array"
                if array:
                    url = next((n for n in url.named_children if n.type != "comment"), None)
                row = _row(file, line, "http", "SWR")
                row.update(method="?", **_target(module, url, ""))
                self.swr.append((caller, row, module.value(extra), _url(module, url), array))
                continue
            origin = module
            base = ""
            if callee.kind == "fetch":
                label = "fetch"
                method = _method(module, extra)
            elif request := _axios(module, fn, args, callee):
                self.tech.add("axios")
                label = "axios"
                origin, url, method, base = request
            else:
                continue
            row = _row(file, line, "http", label)
            row.update(method=method, **_target(origin, url, base))
            self.by_owner[caller].append((row, origin, url, base))
            self.http.append((caller, row))

    def requests(self):
        handled = set()
        for owner, row, loader, raw, array in self.swr:
            if loader.kind == "fetch":
                row["method"] = "GET"
            if loader.kind == "function":
                candidates = self.by_owner[_reference(loader)]
                if len(candidates) == 1:
                    client, module, url, base = candidates[0]
                    if (
                        not self.parents[_reference(loader)]
                        or loader.node.parent.type == "arguments"
                    ):
                        handled.add(id(client))
                    row.update(
                        method=client["method"],
                        **_target(module, url, base, (_first_param(loader, array), raw)),
                    )
                    row["via"] = _row(client["file"], client["line"], "http", client["label"])
            yield owner, row
        for owner, row in self.http:
            if id(row) not in handled:
                yield owner, row

    def paths(self, owner):
        pending = [(owner, ())]
        budget = 128
        while pending and budget > 0:
            key, trail = pending.pop()
            budget -= 1
            if key in trail:
                continue
            path = (key, *trail)
            if key in self.entries or not self.parents[key] or len(path) >= 10:
                steps = [self.functions[p] for p in path if p in self.functions]
                if key in self.entries:
                    for entry in self.entries[key]:
                        yield [entry, *steps]
                else:
                    yield steps
            else:

                def order(p):
                    return (
                        p[0],
                        self.functions.get(p, {}).get("line", 0),
                        self.functions.get(p, {}).get("label", ""),
                    )

                pending.extend(
                    (parent, path) for parent in sorted(self.parents[key], key=order, reverse=True)
                )
        if pending and len(self.issues) < 100:
            self.issues.append({"file": owner[0], "reason": "画面の呼び出し元の追跡上限"})

    def results(self):
        for owner, row in self.requests():
            for steps in self.paths(owner):
                steps.append({k: row[k] for k in ("file", "line", "kind", "label")})
                if row.get("via"):
                    steps.append(row["via"])
                yield {**row, "steps": steps}


def analyze(files):
    """Resolve calls through lexical bindings and unique imports. Never execute the project."""
    client = _Client()
    errors = set()
    modules = parse_modules(files, errors, _ClientModule, _WEB)
    for file, module in modules.items():
        if module is not None:
            try:
                client.index(module)
            except (ValueError, RecursionError):
                errors.add(file)
    calls = []
    for call in client.results():
        if len(calls) >= _MAX_CALLS:
            client.issues.append({"file": call["file"], "reason": "通信経路の出力上限"})
            break
        calls.append(call)
    return {
        "pages": client.pages,
        "calls": calls,
        "errors": sorted(errors),
        "issues": client.issues,
        "technologies": sorted(client.tech),
    }
