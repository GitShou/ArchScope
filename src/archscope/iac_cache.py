"""File-local syntax reuse for the pinned IaC parsers.

Only structural information and positions in the document are cached. Values,
including keys and numbers, are reread from the currently verified document.
Bindings, references, conditions and stack/module relations are always rebuilt.
"""

import hashlib
import json
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

from template_diagram_generator.models import AstNode, SourceLocation
from template_diagram_generator.terraform import _TerraformResolver

from . import jobs

# Do not penalize large or highly generated files with a second costly walk.
MAX_SOURCE = 128 * 1024
MAX_UNIQUE = 2048
MAX_ENTRIES = 1024


class Uncacheable(Exception):
    pass


def _pack(text: str, sections: list) -> bytes:
    spans: list[tuple[int, int, str]] = []
    index: dict[str, int] = {}

    def slot(value):
        if value in index:
            return index[value]
        if len(spans) >= MAX_UNIQUE:
            raise Uncacheable
        raw = value
        kind = ""
        start = text.find(raw)
        if start < 0 and value.startswith("Fn::"):
            raw, kind = value[4:], "intrinsic"
            start = text.find(raw)
        elif start < 0 and value.startswith("${") and value.endswith("}"):
            raw, kind = value[2:-1], "expr"
            start = text.find(raw)
        if start < 0:
            # Quoted escapes or normalized expressions need the full parser.
            raise Uncacheable
        index[value] = len(spans)
        spans.append((start, start + len(raw), kind))
        return index[value]

    def pack(node):
        value, src = node.value, node.source
        path = [slot(p) if isinstance(p, str) else -1 - p for p in src.path]
        if isinstance(value, dict):
            kind, body = "map", [(slot(k), pack(v)) for k, v in value.items()]
        elif isinstance(value, tuple):
            kind, body = "seq", [pack(v) for v in value]
        elif value is None or isinstance(value, bool):
            kind, body = "literal", value
        elif type(value) in (int, float, str):
            kind, body = type(value).__name__, slot(str(value))
        else:
            raise Uncacheable
        return [src.line, src.column, path, kind, body]

    blocks = [[pack(node) for node in section] for section in sections]
    return json.dumps([spans, blocks], separators=(",", ":")).encode()


def _unpack(text: str, name: str, raw: bytes):
    spans, blocks = json.loads(raw)
    strings = []
    for start, end, kind in spans:
        token = text[start:end]
        if kind == "intrinsic":
            token = "Fn::" + token
        if kind == "expr":
            token = "${" + token + "}"
        strings.append(token)

    def restore(data):
        line, column, parts, kind, body = data
        if kind == "map":
            value = {strings[i]: restore(node) for i, node in body}
        elif kind == "seq":
            value = tuple(restore(child) for child in body)
        elif kind == "literal":
            value = body
        else:
            value = {"str": str, "int": int, "float": float}[kind](strings[body])
        path = tuple(strings[i] if i >= 0 else -1 - i for i in parts)
        return AstNode(value, SourceLocation(name, path, line, column))

    return [[restore(node) for node in section] for section in blocks]


def _sections(kind, name, text, parse):
    ctx = jobs.current.get()
    if not ctx or not hasattr(ctx[2], "syntax") or len(text) > MAX_SOURCE:
        return parse()
    encoded = text.encode()
    if len(encoded) > MAX_SOURCE:
        return parse()
    state, _, progress = ctx
    cache = progress.syntax
    key = (kind, hashlib.sha256(name.encode()).digest(), hashlib.sha256(encoded).digest())
    if key in cache:
        cache.move_to_end(key)
        seen = progress.syntax_seen
        if key not in seen:
            state["iac_hits"] = state.get("iac_hits", 0) + 1
            seen.add(key)
        return _unpack(text, name, cache[key])
    result = parse()
    try:
        raw = _pack(text, result)
    except (Uncacheable, RecursionError, ValueError):
        return result
    if len(raw) <= jobs.MAX_SYNTAX_BYTES:
        size = sum(map(len, cache.values())) + len(raw)
        while len(cache) >= MAX_ENTRIES or size > jobs.MAX_SYNTAX_BYTES:
            size -= len(cache.popitem(last=False)[1])
        cache[key] = raw
        progress.syntax_seen.add(key)
    return result


def template(kind, limit, text, source, load):
    return _sections((kind, limit), source.template, text, lambda: [[load(text, source)]])[0][0]


@dataclass(frozen=True)
class _Input:
    """Bind the parser to the exact bytes hashed, including across concurrent edits."""

    path: Path
    data: bytes

    def resolve(self):
        return self.path.resolve()

    def relative_to(self, base):
        return self.path.relative_to(base)

    def open(self, mode):
        assert mode == "rb"
        return BytesIO(self.data)


class TerraformResolver(_TerraformResolver):
    def _read(self, module, path, calls):
        # Keep all path, encoding, size and declaration errors with the pinned
        # resolver. Reuse only one file's declarations, never a resolved module.
        read = super()._read
        if not jobs.current.get() or self._path(path) is None or path.is_symlink():
            return read(module, path, calls)
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_SOURCE + 1)
            if len(data) > MAX_SOURCE:
                return read(module, path, calls)
            text = data.decode("utf-8-sig")
        except (OSError, UnicodeError):
            return read(module, path, calls)
        snapshot = _Input(path, data)

        def declarations():
            isolated = replace(module, resources={}, variables={}, outputs={}, locals={})
            children = {}
            read(isolated, snapshot, children)
            return [
                list(items.values())
                for items in (
                    isolated.resources,
                    isolated.variables,
                    isolated.outputs,
                    isolated.locals,
                    children,
                )
            ]

        name = path.relative_to(self.base).as_posix()
        blocks = _sections("tf", name, text, declarations)
        targets = module.resources, module.variables, module.outputs, module.locals, calls
        additions = []
        for target, section in zip(targets, blocks, strict=True):
            for node in section:
                key = ".".join(node.source.path[1:])
                if key in target:
                    return read(module, snapshot, calls)
                additions.append((target, key, node))
        for target, key, node in additions:
            target[key] = node
