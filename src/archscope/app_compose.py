"""Bounded Compose declarations. Do not interpolate variables or combine files."""

import posixpath
import re

import yaml

from .app_containers import relative

_FILE = re.compile(r"(?:docker-)?compose(?:[.-][\w.-]+)?\.ya?ml", re.IGNORECASE)
_SERVICE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_MAX_SERVICES = 4096
_MAX_FIELDS = 32768


class _Limit(ValueError):
    pass


class _Loader(yaml.SafeLoader):
    remaining = _MAX_FIELDS

    def charge(self, size):
        self.remaining -= size
        if self.remaining < 0:
            raise _Limit


class _Map(dict):
    """Preserve source lines. Local keys override merges, earlier aliases win ties."""

    def __init__(self, loader, node):
        super().__init__()
        self.lines = {}
        inherited = None
        loader.charge(len(node.value))
        for key_node, value_node in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                if inherited is not None:
                    raise ValueError
                value = loader.construct_object(value_node, deep=True)
                inherited = value if isinstance(value, list) else [value]
                continue
            if not isinstance(key_node, yaml.ScalarNode) or key_node.value in self:
                raise ValueError
            key = key_node.value
            self[key] = loader.construct_object(value_node, deep=True)
            self.lines[key] = key_node.start_mark.line + 1
        for parent in inherited or ():
            if not isinstance(parent, _Map):
                raise TypeError
            loader.charge(len(parent) + 1)
            for key, value in parent.items():
                if key not in self:
                    self[key] = value
                    self.lines[key] = parent.lines[key]


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _Map)
# YAML 1.2 treats service names like "on" as strings. Keep this change loader-local.
_BOOL = "tag:yaml.org,2002:bool"
_Loader.yaml_implicit_resolvers = {
    key: [entry for entry in entries if entry[0] != _BOOL]
    for key, entries in _Loader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(_BOOL, re.compile(r"^(?:true|false)$", re.IGNORECASE), list("tTfF"))


def _dependency(value):
    return (
        isinstance(value, _Map)
        and not set(value) - {"condition", "required", "restart"}
        and value.get("condition", "service_started")
        in ("service_started", "service_healthy", "service_completed_successfully")
        and all(type(value.get(k, False)) is bool for k in ("required", "restart"))
    )


def build(config, base):
    if "build" not in config or "extends" in config:
        return None, None
    spec = config["build"]
    if isinstance(spec, str):
        spec = {"context": spec}
    if not isinstance(spec, dict) or any(k in spec for k in ("target", "dockerfile_inline")):
        return None, None
    root = relative(base, spec.get("context", "."))
    return (root, relative(root, spec.get("dockerfile", "Dockerfile"))) if root else (None, None)


class Compose:
    def __init__(self, files: dict[str, str]):
        self.documents: dict[str, dict] = {}
        self.errors: list[str] = []
        self.issues: list[dict] = []
        remaining = _MAX_SERVICES
        for file, text in files.items():
            if not _FILE.fullmatch(posixpath.basename(file)):
                continue
            try:
                doc = yaml.load(text, Loader=_Loader)
                if doc is None:
                    continue
                if not isinstance(doc, dict) or not isinstance(doc.get("services", {}), dict):
                    raise TypeError
                services = doc.get("services", {})
                if len(services) > remaining:
                    raise _Limit
                remaining -= len(services)
                fields = _MAX_FIELDS
                rows = {}
                for name, config in services.items():
                    if not _SERVICE.fullmatch(name) or not isinstance(config, _Map):
                        self.errors.append(file)
                        continue
                    # Repeated service aliases also count when interpreting their collections.
                    fields -= len(config) + sum(
                        len(v) for v in config.values() if isinstance(v, (dict, list))
                    )
                    if fields < 0:
                        raise _Limit
                    rows[name] = (services.lines[name], config)
                if rows:
                    self.documents[file] = rows
            except _Limit:
                self.issues.append({"file": file, "reason": "Compose のサービス数・展開上限"})
            except (ValueError, TypeError, OverflowError, yaml.YAMLError, RecursionError):
                self.errors.append(file)

    def services(self):
        for file, rows in self.documents.items():
            for name, (line, config) in rows.items():
                yield file, line, name, config

    def graph(self, file, stages, vertex, connect):
        """Only declared dependencies in this document can select a sibling."""
        rows = self.documents[file]
        ids = {name: vertex("Docker::Service", name, line) for name, (line, _) in rows.items()}
        for name, (_, config) in rows.items():
            _, docker = build(config, posixpath.dirname(file))
            if docker in stages:
                connect(stages[docker], ids[name], "COMPOSE_BUILD", config.lines["build"])
            needs = config.get("depends_on", [])
            if not isinstance(needs, (list, _Map)):
                self.errors.append(file)
                continue
            missing = False
            for dependency in needs:
                if isinstance(needs, _Map) and not _dependency(needs[dependency]):
                    self.errors.append(file)
                    continue
                if not isinstance(dependency, str) or dependency not in ids or name == dependency:
                    missing = True
                    continue
                line = (
                    needs.lines[dependency]
                    if isinstance(needs, _Map)
                    else config.lines["depends_on"]
                )
                connect(ids[name], ids[dependency], "COMPOSE_DEPENDS_ON", line)
            if missing:
                self.issues.append(
                    {"file": file, "reason": "同じ Compose 内で依存先のサービスを特定できない"}
                )
