"""Extract Express and Next.js endpoints and the order of statically bound Node calls."""

import json
import re
from collections import defaultdict
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import yaml

from .client_analysis import AppModule, app_root, module_factory
from .server_operations import environment, operation
from .server_symbols import ROUTES, Value, arguments, field, parse_modules, property_name

_MAX_ROUTES = 2048
_MAX_CALLS = 4096
_MAX_STEPS = 64
_MAX_DEPTH = 12
_PATH_PART = re.compile(r"(?:[A-Za-z0-9._~-]+|:[A-Za-z_][\w-]*|\{[A-Za-z_][\w.-]*\})")
_SECRET = re.compile(r"(?i)(?:AKIA|ASIA)[A-Z0-9]{16}|[a-f0-9]{32,}|eyJ[\w-]{16,}\.")


def _path(value):
    path = value.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/") or "//" in path or len(path) > 512:
        return
    for part in path.strip("/").split("/"):
        if part and (
            not _PATH_PART.fullmatch(part)
            or part in {".", ".."}
            or len(part) > 64
            or re.fullmatch(r"[a-zA-Z0-9_-]{32,}", part)
            or _SECRET.search(part)
        ):
            return
    return path.rstrip("/") or "/"


def _mapping(node):
    if not isinstance(node, yaml.MappingNode):
        return {}
    result = {}
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode):
            continue
        if key.value in result:
            raise ValueError("duplicate key")
        result[key.value] = (key.start_mark.line + 1, value)
    return result


def _scalar(mapping, key):
    if key in mapping and isinstance(mapping[key][1], yaml.ScalarNode):
        return mapping[key][1].value
    return ""


def _prefixes(mapping, inherited):
    if "servers" not in mapping:
        return inherited
    servers = mapping["servers"][1]
    if not isinstance(servers, yaml.SequenceNode) or len(servers.value) > 64:
        raise ValueError("invalid servers")
    prefixes = set()
    for server in servers.value:
        url = _scalar(_mapping(server), "url")
        path = urlsplit(url).path.rstrip("/")
        if url and "{" not in path and (not path or _path(path)):
            prefixes.add(path)
    return sorted(prefixes)


def _specs(file, source):
    if not re.search(r'(?m)(?:^|[,{])[ \t]*["\x27]?(openapi|swagger)["\x27]?\s*:', source):
        return []
    if file.endswith(".json"):
        json.loads(source)
    root = _mapping(yaml.compose(source, Loader=yaml.BaseLoader))
    if "paths" not in root or not (
        _scalar(root, "openapi").startswith("3.") or _scalar(root, "swagger") == "2.0"
    ):
        return []
    prefixes = _prefixes(root, [_scalar(root, "basePath").rstrip("/")])
    specs = []
    for raw, (_, resource) in _mapping(root["paths"][1]).items():
        if not _path(raw):
            continue
        item = _mapping(resource)
        bases = _prefixes(item, prefixes)
        for method, (line, operation_node) in item.items():
            if method not in ROUTES - {"all"}:
                continue
            for prefix in _prefixes(_mapping(operation_node), bases):
                path = _path(prefix + raw)
                if not path:
                    continue
                specs.append({"file": file, "line": line, "method": method.upper(), "path": path})
                if len(specs) > _MAX_ROUTES:
                    raise ValueError("spec count")
    return specs


def _at(module, node):
    return {"file": module.file, "line": node.start_point.row + 1}


def _label(value):
    if re.fullmatch(r"[A-Za-z_$][\w$]{0,63}", value.name) and not _SECRET.search(value.name):
        return value.name
    return "無名関数"


def _listener(module, node, app, args):
    result = {**_at(module, node), "app": app.module.file, "port": None}
    if args:
        setting = module.value(args[0])
        if setting.kind == "object":
            setting = module.member(setting, "port")
        if setting.kind in {"literal", "port"} and re.fullmatch("[0-9]{1,5}", setting.name):
            port = int(setting.name)
            if 0 < port < 65536:
                result["port"] = port
        if env := environment(setting) or environment(Value("env", setting.env)):
            result["env"] = env
    return result


def _route_path(module, obj):
    for _ in range(16):
        if not obj or obj.type != "call_expression":
            return
        fn = field(obj, "function")
        name = property_name(fn)
        if name == "route":
            args = arguments(obj)
            return module.value(args[0]) if args else Value("unknown")
        if name not in ROUTES:
            return
        obj = field(fn, "object")


def _branch(step, branch):
    if branch:
        step["branch"] = branch
    return step


class _Program:
    def __init__(self) -> None:
        self.endpoints: dict = defaultdict(list)
        self.mounts: dict = defaultdict(list)
        self.middleware: dict = defaultdict(list)
        self.listeners: dict = defaultdict(list)
        self.functions: dict = defaultdict(list)
        self.operations: list = []
        self.apps: dict = {}
        self.visits = 0
        self.issues: list = []

    def unresolved(self, module, call):
        if len(self.issues) < 100:
            self.issues.append(
                {**_at(module, call), "reason": "Express のパスを静的に特定できません"}
            )

    def index(self, module):
        for call, owner, branch in module.calls:
            action = operation(module, call)
            if action:
                action = _branch({**_at(module, call), **action}, branch)
                self.operations.append(action)
                if len(self.operations) > _MAX_CALLS:
                    raise ValueError("operation count")
            fn = field(call, "function")
            if owner:
                callee = None if action else module.value(fn)
                if (
                    action
                    or callee.kind == "function"
                    or (fn.type == "identifier" and callee.kind == "unknown")
                ):
                    self.functions[module, owner].append((call, action, callee, branch))
            method = property_name(fn)
            if method not in ROUTES | {"use", "listen"}:
                continue
            obj = field(fn, "object")
            receiver = module.value(obj)
            if receiver.kind not in {"app", "router"}:
                continue
            args = arguments(call)
            if not args:
                continue
            if len(args) > _MAX_STEPS + 1:
                raise ValueError("handler count")
            if receiver.kind == "app":
                self.apps[receiver] = None
            if method == "listen":
                if receiver.kind == "app":
                    self.listeners[receiver].append(_listener(module, call, receiver, args))
                continue
            before = self.middleware[receiver, module, owner]
            if method == "use":
                first = module.value(args[0])
                if first.kind == "literal":
                    prefix = _path(first.name)
                    args = args[1:]
                elif first.kind in {"router", "function", "app"}:
                    prefix = "/"
                else:
                    if len(args) > 1:
                        self.unresolved(module, call)
                    continue
                if not prefix:
                    self.unresolved(module, call)
                    continue
                for arg in args:
                    value = module.value(arg)
                    if value.kind in {"router", "app"}:
                        self.mounts[receiver].append((value, prefix, tuple(before)))
                    elif value.kind == "function" and len(before) < _MAX_STEPS:
                        before.append((prefix, (module, arg, value)))
                continue
            route = _route_path(module, obj)
            if route is None:
                route = module.value(args[0])
                args = args[1:]
            if not args:
                continue
            if route.kind != "literal" or not (path := _path(route.name)):
                self.unresolved(module, call)
                continue
            handlers = tuple((module, arg, module.value(arg)) for arg in args)
            self.endpoints[receiver].append(
                (module, call, method.upper(), path, handlers, branch, tuple(before))
            )

    def trace(self, handlers, condition) -> list:
        steps: list = []

        def visit(module, node, func, kind, branch, seen, caller=None):
            if len(steps) >= _MAX_STEPS:
                return
            parent = {"caller": caller} if caller is not None else {}
            if func.kind != "function":
                steps.append(
                    _branch(
                        {
                            **_at(module, node),
                            **parent,
                            "label": "未解決の呼び出し",
                            "kind": kind,
                            "reason": "定義を一意に特定できません",
                        },
                        branch,
                    )
                )
                return
            source = func.module
            ref = (source, func.node.id)
            step = _branch(
                {**_at(source, func.node), **parent, "kind": kind, "label": _label(func)}, branch
            )
            # All children refer to this invocation, even after tracing a sibling's subtree.
            index = len(steps)
            steps.append(step)
            if ref in seen or len(seen) >= _MAX_DEPTH:
                step["reason"] = "再帰または追跡上限"
                return
            for call, action, callee, inside in self.functions[ref]:
                if len(steps) >= _MAX_STEPS:
                    step["reason"] = "処理数の上限"
                    break
                if action:
                    steps.append(_branch({**action, "caller": index}, inside or branch))
                else:
                    visit(source, call, callee, "function", inside or branch, seen | {ref}, index)

        for module, node, func in handlers:
            visit(module, node, func, "handler", condition, set())
        return steps

    def routes(self):
        results = []

        # Only an Express application can anchor a mounted route. A router
        # imported by an unrelated application is never assigned a guessed prefix.
        def follow(receiver, prefix, listener, ancestors, middleware):
            if receiver in ancestors or len(ancestors) > _MAX_DEPTH:
                return
            self.visits += 1
            if self.visits > _MAX_CALLS or len(results) >= _MAX_ROUTES:
                raise ValueError("route count")

            def mounted(before):
                return middleware + tuple(
                    ((prefix.rstrip("/") + local).rstrip("/"), handler) for local, handler in before
                )

            for module, node, method, suffix, handlers, branch, before in self.endpoints[receiver]:
                path = _path(prefix.rstrip("/") + suffix)
                if not path:
                    continue
                applicable = tuple(
                    handler
                    for base, handler in mounted(before)
                    if path == base or path.startswith(base + "/")
                )
                steps = self.trace(applicable + handlers, branch)
                handler = handlers[-1][2]
                results.append(
                    {
                        **_at(module, node),
                        "method": method,
                        "path": path,
                        "handler": _label(handler) if handler.kind == "function" else "未解決",
                        "entry": listener["file"],
                        "port": listener["port"],
                        "steps": steps,
                    }
                )
                if len(results) >= _MAX_ROUTES:
                    raise ValueError("route count")
            for child, base, before in self.mounts[receiver]:
                if len(middleware) + len(before) <= _MAX_STEPS:
                    follow(
                        child,
                        prefix.rstrip("/") + base,
                        listener,
                        ancestors | {receiver},
                        mounted(before),
                    )

        for app in self.apps:
            listeners = self.listeners.get(app, [])
            chosen = (
                listeners[0] if len(listeners) == 1 else {"file": app.module.file, "port": None}
            )
            follow(app, "", chosen, set(), ())
        return results


def _next_routes(program, module):
    for method, site in module.methods.items():
        handler = module._exported(method, 0)
        if handler.kind in {"object", "literal"}:
            continue
        yield {
            **_at(module, site),
            "method": method,
            "path": module.entry_path,
            "entry": module.file,
            "port": None,
            "next": True,
            "handler": _label(handler) if handler.kind == "function" else "未解決",
            "steps": program.trace([(module, site, handler)], ""),
        }


def analyze(files: dict[str, str]) -> dict:
    program = _Program()
    specs: list = []
    errors: set[str] = set()
    for file, source in sorted(files.items()):
        ext = PurePosixPath(file).suffix.lower()
        try:
            if ext in (".yaml", ".yml", ".json"):
                specs.extend(_specs(file, source))
        except (ValueError, RecursionError, yaml.YAMLError) as exc:
            errors.add(file)
            # Never retain YAML exception text, document excerpts or input values.
            mark = getattr(exc, "problem_mark", None)
            line = mark.line + 1 if mark else getattr(exc, "lineno", None)
            where = f"（{line}行目）" if line else ""
            if len(program.issues) < 100:
                program.issues.append(
                    {"file": file, "reason": "OpenAPI 定義を解析できません" + where}
                )
    modules = parse_modules(files, errors, module_factory(AppModule, files))
    for file, module in modules.items():
        if module is None:
            continue
        try:
            program.index(module)
        except (ValueError, RecursionError):
            errors.add(file)
    try:
        routes = program.routes()
    except (ValueError, RecursionError):
        routes = []
        errors.update(app.module.file for app in program.apps)
    for file, module in modules.items():
        if module is None or file in errors or not module.methods:
            continue
        if len(routes) + len(module.methods) > _MAX_ROUTES:
            program.issues.append({"file": file, "reason": "APIの出力上限"})
            break
        try:
            routes.extend(list(_next_routes(program, module)))
        except (ValueError, RecursionError):
            errors.add(file)
    for row in (*routes, *specs):
        if root := app_root(row.get("entry") or row["file"], files):
            row["app_root"] = root
    return {
        "routes": routes,
        "specs": specs,
        "operations": program.operations[:_MAX_CALLS],
        "listeners": [entry for rows in program.listeners.values() for entry in rows],
        "errors": sorted(errors),
        "issues": program.issues,
    }
