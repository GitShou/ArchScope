"""Bounded local evidence for investigation. No evaluation of imported code."""

import ast
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path, PureWindowsPath

from .python_ops import OPS, _scope_bindings

_APP = {
    "APP_DEPLOYMENT": "AppDeployment",
    "APP_ENV": "AppEnvironment",
    "APP_DATABASE": "AppDatabase",
    "APP_HTTP": "AppHTTP",
    "APP_WRAPPER": "AppWrapper",
}
_APP.update(
    {
        "APP_REQUEST": "AppRequest",
        "APP_ROUTE": "AppRoute",
        "APP_STORAGE": "AppStorage",
        "APP_SDK": "AppSdk",
        "APP_CALL": "AppCall",
    }
)
_QUESTIONS = {
    "database": "AppDatabaseTarget",
    "sdk": "AppSdkTarget",
    "http": "AppApiTarget",
    "proxy": "AppApiTarget",
}
APP_TARGETS = frozenset(_QUESTIONS.values())
APP_OPERATIONS = frozenset(_APP.values()) | APP_TARGETS
_MAX_ROWS = 32
_MAX_FILES = 96
_MAX_BYTES = 8 * 1024**2
_MAX_SITES = 20
_MAX_STEPS = 512
_MAX_DEPTH = 6
_STAGES = {
    "page",
    "component",
    "hook",
    "http",
    "proxy",
    "route",
    "container",
    "handler",
    "function",
    "spec",
}
_KINDS = {
    *_STAGES,
    "source",
    "target",
    "via",
    "handler",
    "import",
    "class",
    "method",
    "function",
    "call",
    "sdk",
    "binding",
}
_FILES = {
    ".tsx",
    ".jsx",
    ".mjs",
    ".cjs",
    ".conf",
    ".py",
    ".js",
    ".ts",
    ".php",
    ".tf",
    ".yaml",
    ".yml",
    ".json",
    ".template",
    ".ps1",
    ".sh",
}
_DENIED = {"node_modules", "build", "dist", "diagram-output", "__pycache__"}


def _hash(name):
    return hashlib.sha256(name.encode("utf8")).hexdigest()


def source_bindings(graph, index) -> list[dict]:
    """Keep only resolved environment references and one-way selectors, never raw names."""
    rows = []
    for source, refs in index.items():
        if not refs:
            continue
        r = graph.resources[source]
        p = r.evaluated_properties
        handler = p.property("Handler") or p.property("handler")
        if not handler or handler.kind != "literal" or not isinstance(handler.value, str):
            continue
        runtime = p.property("Runtime") or p.property("runtime")
        if runtime and (runtime.kind != "literal" or not str(runtime.value).startswith("python")):
            continue
        match = re.fullmatch(
            r"([A-Za-z_]\w*(?:[./][A-Za-z_]\w*){0,7})\.([A-Za-z_]\w*)", handler.value
        )
        if not match:
            continue
        for ref in refs:
            if (
                ref.status != "resolved"
                or ref.kind not in ("REF", "TERRAFORM_REFERENCE")
                or ref.attribute is not None
                or len(ref.resolved_target_ids) != 1
                or not isinstance(ref.path[-1], str)
            ):
                continue
            target = graph.resources.get(ref.resolved_target_ids[0])
            if (
                not target
                or target.condition_state != "true"
                or not any(target.type == op[3] for op in OPS.values())
            ):
                continue
            rows.append(
                {
                    "from": source,
                    "to": target.id,
                    "reference": ref.id,
                    "module_hash": _hash(match[1].replace(".", "/")),
                    "symbol_hash": _hash(match[2]),
                    "environment_hash": _hash(ref.path[-1]),
                }
            )
            # Never retain a prefix of an ambiguous group.
            if len(rows) > 2048:
                return []
    return rows


class _Files:
    """Read known files once per pass, never follow reparse points or scan whole folders."""

    def __init__(self, repo):
        self.repo = repo
        self.cache = {}
        self.remaining = _MAX_BYTES
        self.steps = _MAX_STEPS
        self.asts = {}
        self.node_budget = 100000
        self.limited = False

    def spend(self):
        self.steps -= 1
        if self.steps < 0:
            self.limited = True
            raise ValueError

    def path(self, file):
        if (
            not isinstance(file, str)
            or not file
            or len(file) > 1024
            or any(c in file for c in "\\:\0")
        ):
            raise ValueError
        parts = file.split("/")
        if any(
            not k
            or k.startswith(".")
            or k.endswith((" ", "."))
            or k.casefold() in _DENIED
            or PureWindowsPath(k).is_reserved()
            for k in parts
        ):
            raise ValueError
        if isinstance(self.repo, dict):
            root = self.repo.get(parts.pop(0))
        else:
            root = self.repo
        if not parts or not isinstance(root, Path):
            raise ValueError
        here = root
        if root.is_symlink() or root.is_junction():
            raise ValueError
        for part in parts:
            here = here / part
            if here.is_symlink() or here.is_junction():
                raise ValueError
        if not here.resolve().is_relative_to(root.resolve()):
            raise ValueError
        return here

    def read(self, file):
        if file in self.cache:
            return self.cache[file]
        self.spend()
        path = self.path(file)
        if (
            path.suffix.lower() not in _FILES
            and path.name != "Dockerfile"
            and not path.name.startswith("Dockerfile.")
        ):
            raise ValueError
        limit = min(
            2**20
            if path.suffix.lower() in {".py", ".js", ".ts", ".php", ".tsx", ".jsx", ".mjs", ".cjs"}
            else 2**21,
            self.remaining,
        )
        if not path.is_file():
            raise ValueError
        if len(self.cache) >= _MAX_FILES or path.stat().st_size > limit:
            self.limited = True
            raise ValueError
        with path.open("rb") as fh:
            raw = fh.read(limit + 1)
        if len(raw) > limit:
            self.limited = True
            raise ValueError
        if b"\0" in raw:
            raise ValueError
        self.remaining -= len(raw)
        lines = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        self.cache[file] = (
            raw,
            hashlib.sha256(raw).hexdigest(),
            lines.count(b"\n") + int(bool(lines) and not lines.endswith(b"\n")),
        )
        return self.cache[file]

    def site(self, file, line, kind):
        _, digest, count = self.read(file)
        if type(line) is not int or not 1 <= line <= count or kind not in _KINDS:
            raise ValueError
        return {"kind": kind, "file": file, "line": line, "source_digest": digest}

    def python(self, file):
        if file not in self.asts:
            if not file.endswith(".py") or self.path(file[:-3] + "/__init__.py").exists():
                raise ValueError
            raw, _, _ = self.read(file)
            tree = ast.parse(raw.decode("utf-8-sig"))
            for _ in ast.walk(tree):
                self.node_budget -= 1
                if self.node_budget < 0:
                    self.limited = True
                    raise ValueError
            counts = _scope_bindings(tree)
            if "*" in counts:
                raise ValueError
            self.asts[file] = tree, counts
        return self.asts[file]


def _receipt(row):
    # Bind all sites and their order to the local candidate, including any intermediate link.
    fields = (
        "from",
        "to",
        "operation",
        "reference",
        "file",
        "line",
        "source_digest",
        "sites",
        "column",
        "step_index",
        "review_edge",
        "conditional",
    )
    return _hash(json.dumps([row.get(k) for k in fields], sort_keys=True))


def _candidate(a, b, op, ref, sites, main, **extra):
    if len(sites) > _MAX_SITES:
        raise ValueError
    row = {
        "from": a,
        "to": b,
        "operation": op,
        "reference": ref,
        "sites": sites,
        "related": True,
        "file": main["file"],
        "line": main["line"],
        "source_digest": main["source_digest"],
        **extra,
    }
    row["trace_digest"] = _receipt(row)
    return row


def _active(nodes, ident):
    node = nodes.get(ident)
    return node and node.get("state") == "true" and node.get("tf_instances") != []


def _application(edge, nodes, files):
    kind = edge["kind"]
    a, b = edge["source_id"], edge["target_id"]
    if (
        a == b
        or edge.get("status") != "conditional"
        or edge.get("origin") != "automatic"
        or not _active(nodes, a)
        or not _active(nodes, b)
        or not edge.get("id")
    ):
        raise ValueError
    evidence = edge.get("evidence_sites", [])
    if not 2 <= len(evidence) <= 5 or evidence[0]["node"] != a or evidence[-1]["node"] != b:
        raise ValueError
    sites = []
    for i, site in enumerate(evidence):
        entity = site["node"]
        if not _active(nodes, entity):
            raise ValueError
        file = site["template"]
        node = nodes[entity]
        role = "source" if not i else "target" if i == len(evidence) - 1 else "via"
        if node.get("repository") and file.partition("/")[0] != node["repository"]:
            raise ValueError
        if file != node["source"]["template"] and not (
            role == "via"
            and edge.get("rule_id") == "app.container_image"
            and entity == a
            and file.endswith((".ps1", ".sh"))
        ):
            raise ValueError
        sites.append(files.site(file, site["line"], role))
    return _candidate(a, b, _APP[kind], edge["id"], sites, sites[0], review_edge=edge["id"])


_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_ERRORS = (ValueError, KeyError, TypeError, IndexError, OSError, SyntaxError, RecursionError)


def _definition(tree, name, counts):
    if counts[name] != 1:
        return None
    return next(
        (
            obj
            for obj in tree.body
            if isinstance(obj, (*_FUNCTION, ast.ClassDef))
            and obj.name == name
            and not obj.decorator_list
        ),
        None,
    )


class _Trace:
    """Follow a direct call chain, not every SDK-looking name in a module."""

    def __init__(self, files, prefix):
        self.files = files
        self.prefix = prefix
        self.seen = set()

    def imported(self, file, func, hidden):
        if isinstance(func, ast.Name):
            alias, attribute = func.id, None
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            alias, attribute = func.value.id, func.attr
        else:
            return None
        if alias in hidden:
            return None
        tree, counts = self.files.python(file)
        if counts[alias] != 1:
            return None
        if not attribute and (obj := _definition(tree, alias, counts)):
            return file, obj, []
        for node in tree.body:
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for item in node.names:
                if (item.asname or item.name) != alias:
                    continue
                prefix = self.prefix
                if isinstance(node, ast.ImportFrom):
                    if attribute or not node.module or node.level > 1:
                        continue
                    if node.level:
                        if "/" not in file.removeprefix(self.prefix):
                            continue
                        prefix = file.rpartition("/")[0] + "/"
                    module, member = node.module, item.name
                elif attribute:
                    module, member = item.name, attribute
                else:
                    continue
                if module.partition(".")[0] in {"os", "boto3", "botocore", "sys"}:
                    continue
                target = prefix + module.replace(".", "/")
                self.files.spend()
                other = target + ".py"
                root, bindings = self.files.python(other)
                if obj := _definition(root, member, bindings):
                    return other, obj, [self.files.site(file, node.lineno, "import")]
        return None

    def follow(self, file, fn, trail, owner=None, depth=0):
        if (file, fn.lineno) in self.seen:
            return
        if depth > _MAX_DEPTH or len(trail) + 3 > _MAX_SITES:
            self.files.limited = True
            return
        self.files.spend()
        self.seen.add((file, fn.lineno))
        kind = "method" if owner else "function" if depth else "handler"
        trail = [*trail, self.files.site(file, fn.lineno, kind)]
        args = fn.args
        positional = [*args.posonlyargs, *args.args]
        hidden = {a.arg for a in [*positional, *args.kwonlyargs, args.vararg, args.kwarg] if a}
        bindings = _scope_bindings(fn)
        hidden.update(bindings)
        root, module_names = self.files.python(file)
        os_imported = (
            "os" not in hidden
            and module_names["os"] == 1
            and any(
                isinstance(node, ast.Import)
                and any(a.name == "os" and a.asname in (None, "os") for a in node.names)
                for node in root.body
            )
        )
        instances = {}
        if owner and positional and positional[0].arg not in bindings:
            instances[positional[0].arg] = (file, owner, [])

        def lookup(func):
            try:
                return self.imported(file, func, hidden)
            except _ERRORS:
                return None

        for action in fn.body:
            if isinstance(action, ast.Raise):
                break
            if not isinstance(action, (ast.Assign, ast.AnnAssign, ast.Return, ast.Expr)):
                continue
            call = action.value
            if isinstance(call, ast.Await):
                call = call.value
            if not isinstance(call, ast.Call):
                if isinstance(action, ast.Return):
                    break
                continue
            self.files.spend()
            func = call.func
            next_path = [*trail, self.files.site(file, call.lineno, "call")]
            dest = lookup(func)
            if dest:
                other, obj, via = dest
                if isinstance(obj, _FUNCTION):
                    yield from self.follow(other, obj, next_path + via, depth=depth + 1)
                elif (
                    isinstance(action, ast.Assign)
                    and len(action.targets) == 1
                    and isinstance(action.targets[0], ast.Name)
                ):
                    name = action.targets[0].id
                    if bindings[name] == 1:
                        instances[name] = other, obj, [next_path[-1], *via]
            elif isinstance(func, ast.Attribute):
                receiver = func.value
                bound = instances.get(receiver.id) if isinstance(receiver, ast.Name) else None
                if isinstance(receiver, ast.Call):
                    bound = lookup(receiver.func)
                if bound:
                    other, cls, via = bound
                    if isinstance(cls, ast.ClassDef) and not cls.bases and not cls.keywords:
                        member = _definition(cls, func.attr, _scope_bindings(cls))
                        if isinstance(member, _FUNCTION):
                            extra = [*next_path, *via, self.files.site(other, cls.lineno, "class")]
                            yield from self.follow(other, member, extra, cls, depth + 1)
                elif func.attr in OPS and not any(
                    kw.arg is None
                    or (
                        kw.arg == OPS[func.attr][2]
                        and isinstance(kw.value, ast.Name)
                        and (kw.value.id in bindings or kw.value.id in module_names)
                    )
                    for kw in call.keywords
                ):
                    yield (
                        OPS[func.attr],
                        call,
                        [*trail, self.files.site(file, call.lineno, "sdk")],
                        os_imported,
                    )
            if isinstance(action, ast.Return):
                break


def _env_literal(expr):
    if isinstance(expr, ast.Subscript):
        arg = expr.slice
        value = expr.value
    elif isinstance(expr, ast.Call) and expr.args:
        arg = expr.args[0]
        value = expr.func
        if isinstance(value, ast.Attribute) and value.attr == "get":
            value = value.value
    else:
        return None
    if (
        isinstance(value, ast.Attribute)
        and value.attr in ("environ", "getenv")
        and isinstance(value.value, ast.Name)
        and value.value.id == "os"
        and isinstance(arg, ast.Constant)
        and isinstance(arg.value, str)
    ):
        return _hash(arg.value)
    return None


def _matches(call, op, bindings, os_imported):
    arg = next((item.value for item in call.keywords if item.arg == op[2]), None)
    if isinstance(arg, ast.IfExp):
        branches = [_env_literal(arg.body), _env_literal(arg.orelse)]
        if not os_imported or not all(branches) or isinstance(arg.test, ast.Constant):
            return []
    elif arg is None or isinstance(arg, (ast.Name, ast.Attribute)):
        branches = [None]
    else:
        # Never replace a fixed string or an opaque expression with a guessed binding.
        env = _env_literal(arg)
        if not os_imported or not env:
            return []
        branches = [env]
    choices = []
    for env in branches:
        refs = [r for r in bindings if not env or r["environment_hash"] == env]
        if len(refs) != 1:
            return []
        choices.append(refs[0])
    return choices


def _sdk(data, files, entries):
    nodes = data["nodes"]
    resources = defaultdict(list)
    for record in data.get("_source_bindings", ()):
        source, target = record["from"], record["to"]
        if _active(nodes, source) and _active(nodes, target):
            resources[source].append(record)
    for source, refs in resources.items():
        binding = refs[0]
        potential = [
            (name, base)
            for name, base in entries[source]
            if name.endswith(".py")
            and _hash(name.removeprefix(base)[:-3]) == binding["module_hash"]
        ]
        if len(potential) != 1:
            continue
        file, prefix = potential[0]
        try:
            tree, counts = files.python(file)
            symbol = next(
                (
                    f.name
                    for f in tree.body
                    if isinstance(f, _FUNCTION) and _hash(f.name) == binding["symbol_hash"]
                ),
                None,
            )
            fn = _definition(tree, symbol, counts)
            if not isinstance(fn, _FUNCTION):
                continue
            for op, call, trail, os_imported in _Trace(files, prefix).follow(file, fn, []):
                matches = _matches(
                    call, op, [r for r in refs if nodes[r["to"]]["type"] == op[3]], os_imported
                )
                for bind in matches:
                    ref = data["references"][bind["reference"]]
                    if (
                        ref.get("status") != "resolved"
                        or ref["source_entity"] != source
                        or ref["resolved_target_ids"] != [bind["to"]]
                    ):
                        continue
                    declaration = ref["source"]
                    site = files.site(declaration["template"], declaration["line"], "binding")
                    yield _candidate(
                        source,
                        bind["to"],
                        op[1],
                        bind["reference"],
                        [site, *trail],
                        trail[-1],
                        column=call.col_offset,
                        conditional=len(matches) > 1,
                    )
        except _ERRORS:
            continue


def _unresolved(data, files):
    """Only investigate targets already constrained by service type or HTTP path."""
    nodes = data["nodes"]
    seen = set()
    for flow in data.get("application", {}).get("flows", ()):
        for index, step in enumerate(flow["steps"]):
            kind = step["kind"]
            op = _QUESTIONS.get(kind)
            if op and step["status"] == "unresolved":
                for b in step.get("candidates", ()):
                    a = step["node"]
                    tag = a, b, op, step["file"], step["line"], flow["id"], index
                    if tag in seen or not _active(nodes, a) or not _active(nodes, b):
                        continue
                    seen.add(tag)
                    if len(seen) > _MAX_ROWS or files.steps <= 0:
                        files.limited = True
                        return
                    try:
                        sites = []
                        chain = set()
                        parent = step.get("caller")
                        while parent is not None and 0 <= parent < index and parent not in chain:
                            chain.add(parent)
                            parent = flow["steps"][parent].get("caller")
                        # Only prune siblings inside Express. Client functions are already
                        # on the selected path, including loaders that precede HTTP.
                        route_index = min(chain, default=index)
                        trail = [
                            prior
                            for k, prior in enumerate(flow["steps"][:index])
                            if prior["kind"] in _STAGES
                            and (
                                prior["kind"] not in {"handler", "function"}
                                or k in chain
                                or k < route_index
                            )
                        ]
                        # Preserve every referenced file, including nginx upstreams.
                        # Multiple rows in one config are covered by the same file digest.
                        seen_files = set()
                        for previous in [*trail, step]:
                            role = previous["kind"]
                            refs = previous.get("sites") or (
                                [previous] if previous is not step else []
                            )
                            for site in refs:
                                name = site["file"]
                                if isinstance(files.repo, dict):
                                    name = previous["repository"] + "/" + name
                                if role in {"container", "proxy"} and (name, role) in seen_files:
                                    continue
                                seen_files.add((name, role))
                                sites.append(files.site(name, site["line"], role))
                        main = files.site(nodes[a]["source"]["template"], step["line"], "source")
                        dest = nodes[b]["source"]
                        target = files.site(dest["template"], dest["line"], "target")
                        yield _candidate(
                            a,
                            b,
                            op,
                            flow["id"],
                            [*sites, main, target],
                            main,
                            conditional=True,
                            step_index=index,
                        )
                    except _ERRORS:
                        continue


def discover_sources(
    data: dict, repo: Path | dict[str, Path], *, limits: list[str] | None = None
) -> list[dict]:
    """Return additional rows only. Existing candidates and graph records stay immutable."""
    files = _Files(repo)
    entries = defaultdict(set)
    apps: list[dict] = []
    seen = set()
    for row in [*data.get("candidates", ()), *data.get("code_operations", ())]:
        source = row.get("source", row)
        file = source.get("file", "")
        seen.add(
            (
                row["from"],
                row["operation"],
                file,
                source.get("operation_line", source.get("line")),
                row["to"],
                row.get("column"),
            )
        )
        if file.endswith(".py"):
            key = data["nodes"].get(row["from"], {}).get("repository")
            entries[row["from"]].add((file, key + "/" if key else ""))
    additions = list(_unresolved(data, files))
    for edge in data.get("edges", ()):
        if edge.get("kind") not in _APP:
            continue
        if len(apps) >= _MAX_ROWS or files.steps <= 0:
            files.limited = True
            break
        try:
            app = _application(edge, data["nodes"], files)
        except _ERRORS:
            continue
        apps.append(app)
        if edge.get("rule_id") == "app.handler":
            key = data["nodes"][app["from"]].get("repository")
            entries[app["to"]].add((app["file"], key + "/" if key else ""))
    result = additions
    for item in _sdk(data, files, entries):
        key = item["from"], item["operation"], item["file"], item["line"], item["to"]
        if (*key, None) not in seen and (*key, item["column"]) not in seen:
            result.append(item)
            seen.add((*key, item["column"]))
            if len(result) > _MAX_ROWS:
                break
    if (
        limits is not None
        and (files.limited or len(result) + len(apps) > _MAX_ROWS)
        and "INVESTIGATION_SOURCE_LIMIT" not in limits
    ):
        limits.append("INVESTIGATION_SOURCE_LIMIT")
    return [*result, *apps][:_MAX_ROWS]


def inspect_related(repo: Path | dict[str, Path], row: dict) -> dict:
    """Re-read every piece of evidence. Only return fixed vocabulary and primitive counts."""
    try:
        if row.get("related") is not True or row.get("trace_digest") != _receipt(row):
            raise ValueError
        files = _Files(repo)
        sites = row["sites"]
        if not isinstance(sites, list) or not 2 <= len(sites) <= _MAX_SITES:
            raise ValueError
        repos = set()
        for site in sites:
            if files.site(site["file"], site["line"], site["kind"]) != site:
                raise ValueError
            if isinstance(repo, dict):
                repos.add(site["file"].partition("/")[0])
        op = row["operation"]
        info = {
            "operation": op,
            "source_unchanged": True,
            "files": len(files.cache),
            "sites": len(sites),
            "cross_repository": len(repos) > 1,
        }
        if row.get("review_edge"):
            if op not in APP_OPERATIONS:
                raise ValueError
            return {**info, "conditional": True}
        if op in _QUESTIONS.values():
            if [s["kind"] for s in sites[-2:]] != ["source", "target"]:
                raise ValueError
            return {
                **info,
                "conditional": True,
                "functions": sum(s["kind"] in {"function", "handler"} for s in sites),
                "routes": sum(s["kind"] == "route" for s in sites),
                "proxies": sum(s["kind"] == "proxy" for s in sites),
                "containers": sum(s["kind"] == "container" for s in sites),
                "configuration_files": sum(
                    Path(f).suffix.lower() in {".json", ".yaml", ".yml", ".conf", ".tf"}
                    or Path(f).name.startswith("Dockerfile")
                    for f in files.cache
                ),
            }
        if sites[-1]["kind"] != "sdk":
            raise ValueError
        # A newly added package can make a previously unique import ambiguous
        # even when no previously observed file has changed.
        for file in files.cache:
            if file.endswith(".py"):
                files.python(file)
        tree, _ = files.python(row["file"])
        for n in ast.walk(tree):
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr in OPS
                and OPS[n.func.attr][1] == op
                and (n.lineno, n.col_offset) == (row["line"], row["column"])
            ):
                return {
                    **info,
                    "conditional": row.get("conditional") is True,
                    "functions": sum(s["kind"] in ("handler", "function", "method") for s in sites),
                    "methods": sum(s["kind"] == "method" for s in sites),
                    "arguments": len(n.args) + len(n.keywords),
                    "explicit_destination": any(k.arg == OPS[n.func.attr][2] for k in n.keywords),
                }
    except _ERRORS:
        raise ValueError("invalid evidence") from None
    raise ValueError("invalid evidence")
