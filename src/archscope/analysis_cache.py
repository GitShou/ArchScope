"""Project-local analysis reuse. No active context means a full offline analysis."""

import hashlib
import json
import sys
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import NotRequired, TypedDict

from .input_files import EXCLUDED_DIRS, MAX_FILE_BYTES, OMISSIONS, analysis_file

MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_SYNTAX_BYTES = 16 * 1024 * 1024
MAX_SYNTAX_ENTRIES = 1024


class CacheCounts(TypedDict):
    analysed: int
    reused: int
    file_hits: NotRequired[int]
    iac_hits: NotRequired[int]


@dataclass(slots=True)
class AnalysisCache:
    """One store per project. Only one analysis may write to it at a time."""

    graphs: OrderedDict[bytes, tuple[dict, int]] = field(default_factory=OrderedDict)
    facts: OrderedDict[tuple, list] = field(default_factory=OrderedDict)
    syntax: OrderedDict[tuple, bytes] = field(default_factory=OrderedDict)

    def sizes(self) -> dict[str, int]:
        return {
            "graphs": len(self.graphs),
            "bytes": sum(n for _, n in self.graphs.copy().values()),
            "limit_bytes": MAX_CACHE_BYTES,
            "files": len(self.facts) + len(self.syntax),
            "syntax_bytes": sum(map(len, self.syntax.copy().values())),
            "syntax_limit_bytes": MAX_SYNTAX_BYTES,
        }

    def clear(self) -> None:
        self.graphs.clear()
        self.facts.clear()
        self.syntax.clear()

    @contextmanager
    def activate(
        self, check: Callable[[], None], counts: CacheCounts | None = None
    ) -> Iterator["CacheContext"]:
        if counts is None:
            counts = CacheCounts(analysed=0, reused=0)
        context = CacheContext(self, check, counts)
        token = current.set(context)
        try:
            yield context
        finally:
            current.reset(token)


@dataclass(slots=True)
class CacheContext:
    """Per-run cancellation and counters. Never attach request state to a cached entry."""

    cache: AnalysisCache
    check: Callable[[], None]
    counts: CacheCounts
    syntax_seen: set[tuple] = field(default_factory=set)

    def syntax_for(self, key: tuple) -> bytes | None:
        self.check()
        syntax = self.cache.syntax
        if key not in syntax:
            return None
        syntax.move_to_end(key)
        if key not in self.syntax_seen:
            self.counts["iac_hits"] = self.counts.get("iac_hits", 0) + 1
            self.syntax_seen.add(key)
        return syntax[key]

    def remember_syntax(self, key: tuple, raw: bytes) -> None:
        if len(raw) > MAX_SYNTAX_BYTES:
            return
        syntax = self.cache.syntax
        size = sum(map(len, syntax.values())) + len(raw)
        while len(syntax) >= MAX_SYNTAX_ENTRIES or size > MAX_SYNTAX_BYTES:
            size -= len(syntax.popitem(last=False)[1])
        syntax[key] = raw
        self.syntax_seen.add(key)


current: ContextVar[CacheContext | None] = ContextVar("archscope_analysis_cache", default=None)
_covered = ContextVar("archscope_cache_covered", default=False)


def observe_input_candidate(base: Path, candidate: Path) -> None:
    # A new local import or a longer S3 suffix can change the resolved graph,
    # even if that candidate does not yet exist when we populate the cache.
    if _covered.get() and any(
        part.lower() in EXCLUDED_DIRS for part in candidate.relative_to(base).parts[:-1]
    ):
        _covered.set(False)


def fingerprint(
    base: Path, settings: dict, preview: bool, *, templates: list[str] | None = None
) -> bytes | None:
    # A file can become inaccessible between walking and reading. Let the
    # analyzer report the omission, without reading or populating the cache.
    try:
        return _fingerprint(base, settings, preview, templates)
    except InterruptedError:
        raise
    except OSError:
        return None


def _fingerprint(
    base: Path, settings: dict, preview: bool, templates: list[str] | None
) -> bytes | None:
    # The CLI accepts explicitly configured templates regardless of extension.
    # Match them during the normal walk so a missing/excluded file, symlink or
    # out-of-scope path can never supply a cache hit or be read by this shortcut.
    roots = settings.get("roots", []) if isinstance(settings, dict) else None
    if not isinstance(roots, list):
        return None
    # The resolver reports nested templates and Terraform module directories only
    # after parsing. Never cache a graph unless the normal walk covered them all.
    uncovered = {base / path for path in templates or ()}
    required: set[Path] = set()
    directories: set[Path] = set()
    for root in roots:
        if not isinstance(root, dict) or not isinstance(root.get("path"), str):
            return None
        if root.get("kind") == "cfn":
            required.add(base / root["path"])
        elif root.get("kind") == "terraform":
            directories.add(base / root["path"])
    stamp = hashlib.sha256(json.dumps([str(base), settings, preview], sort_keys=True).encode())
    files = []
    for directory, dirs, names in base.walk(on_error=raise_io):
        directories.discard(directory)
        uncovered.discard(directory)
        dirs[:] = [d for d in dirs if d.lower() not in EXCLUDED_DIRS]
        if any((directory / d).is_symlink() or (directory / d).is_junction() for d in dirs):
            return None
        for name in names:
            f = directory / name
            if f not in required and name != OMISSIONS and not analysis_file(f):
                continue
            if f.is_symlink() or not f.is_file() or f.stat().st_size > MAX_FILE_BYTES:
                return None
            files.append(f)
            required.discard(f)
            uncovered.discard(f)
    if required or directories or uncovered:
        return None
    for file in sorted(files):
        stamp.update(json.dumps(file.relative_to(base).as_posix()).encode())
        with file.open("rb") as stream:
            stamp.update(hashlib.file_digest(stream, "sha256").digest())
    return stamp.digest()


def raise_io(error: OSError) -> None:
    raise error


def _copy_graph(value):
    """Graphs are acyclic JSON trees. Share immutable leaves, never mutable containers."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return {key: _copy_graph(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_graph(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_copy_graph(item) for item in value)
    return value


def _graph_bytes(value) -> int:
    # Deliberately overestimate shared strings. Charged only on a cache miss.
    size = sys.getsizeof(value)
    if isinstance(value, str):
        return size
    if isinstance(value, dict):
        return size + sum(map(sys.getsizeof, value)) + sum(map(_graph_bytes, value.values()))
    if isinstance(value, (tuple, list)):
        return size + sum(map(_graph_bytes, value))
    return size


def analyse_cached(base: Path, settings: dict, preview: bool, fn: Callable[[], dict]) -> dict:
    ctx = current.get()
    if not ctx:
        return fn()
    cache = ctx.cache.graphs
    ctx.check()
    key = fingerprint(base, settings, preview)
    ctx.check()
    if key and key in cache:
        ctx.counts["reused"] += 1
        cache.move_to_end(key)
        return _copy_graph(cache[key][0])
    token = _covered.set(True)
    try:
        result = fn()
        covered = _covered.get()
    finally:
        _covered.reset(token)
    if (
        key
        and covered
        and not result["metadata"].get("partial")
        and fingerprint(base, settings, preview, templates=result["metadata"].get("templates"))
        == key
    ):
        size = _graph_bytes(result)
        if size <= MAX_CACHE_BYTES:
            while len(cache) >= 32 or size + sum(n for _, n in cache.values()) > MAX_CACHE_BYTES:
                cache.popitem(last=False)
            cache[key] = _copy_graph(result), size
    ctx.counts["analysed"] += 1
    ctx.check()
    return result


def file_facts(key: tuple, compute: Callable[[], list]) -> list:
    """Only cache extracted symbols or redacted facts. Rejoin dependencies each run."""
    ctx = current.get()
    if not ctx:
        return compute()
    ctx.check()
    cache = ctx.cache.facts
    if key in cache:
        ctx.counts["file_hits"] = ctx.counts.get("file_hits", 0) + 1
        cache.move_to_end(key)
        return cache[key]
    result = compute()
    if len(result) < 4096:
        cache[key] = result
        if len(cache) > 1024:
            cache.popitem(last=False)
    return result
