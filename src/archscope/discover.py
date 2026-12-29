"""Discover root candidates without loading arbitrary YAML tags or running builds."""

import hashlib
import os
import re
from collections.abc import Iterator
from pathlib import Path

import hcl2
import yaml
from lark.exceptions import LarkError
from template_diagram_generator.loader import TemplateError
from template_diagram_generator.models import RootInput
from template_diagram_generator.resolver import ResolveError

from .cfn import evaluate, local_template
from .input_files import EXCLUDED_DIRS, IAC_EXTENSIONS, MAX_FILE_BYTES


def _module_sources(text: str) -> Iterator[str]:
    if "module" not in text or "source" not in text:
        return
    try:
        modules = hcl2.loads(text).get("module", [])
    except (LarkError, RecursionError, ValueError):
        # The resolver reports syntax errors. Never drop other roots based on a partial parse.
        return
    if not isinstance(modules, list):
        return
    for block in modules:
        if not isinstance(block, dict):
            continue
        for body in block.values():
            source = body.get("source") if isinstance(body, dict) else None
            if (
                isinstance(source, str)
                and source.startswith(("./", "../"))
                and "${" not in source
                and "%{" not in source
            ):
                yield source


def root_id(scope, key: str) -> str:
    return "R" + "".join(f"{len(s)}_{s}" for s in scope) + "__" + key


def _descendants(base: Path, stacks: list[RootInput], inputs: dict) -> dict[Path, set[Path]]:
    graph, schema, _, _ = evaluate(base, stacks, inputs)
    descendants = {
        base / item["file"]: {base / child["file"] for child in item["children"].values()}
        for item in schema.values()
    }
    # The resolver evaluates inactive URLs but deliberately does not load those
    # children. Do not resurrect a disabled stack as an independent live root.
    inactive: dict[Path, set[Path]] = {}
    for r in graph.resources.values():
        if r.type != "AWS::CloudFormation::Stack" or r.condition_state != "false":
            continue
        url = r.evaluated_properties.property("TemplateURL")
        if not url or url.kind != "literal" or not isinstance(url.value, str):
            continue
        parent = (base / r.source.template).parent
        relative = local_template(base, parent, url.value)
        if relative:
            child = base / relative
        elif url.value and not re.search(r"[:?#]", url.value) and not Path(url.value).anchor:
            child = Path(os.path.normpath(parent / url.value))
        else:
            continue
        root = base / schema[r.stack_id.partition("/")[0]]["file"]
        if child != root and child not in descendants[root]:
            inactive.setdefault(root, set()).add(child)
    # An inactive child has no instantiated subtree. Follow its identified
    # descendants too, stopping at cycles and at already instantiated children.
    for root, children in inactive.items():
        pending = children.copy()
        while pending:
            child = pending.pop()
            if child == root or child in descendants[root]:
                continue
            descendants[root].add(child)
            pending.update(descendants.get(child, ()))
            pending.update(inactive.get(child, ()))
    return descendants


def _nested_templates(base: Path, stacks: list[RootInput], inputs: dict) -> set[Path]:
    # Resolve imports between stacks together. Leave failed candidates in the
    # normal analysis path so their diagnostics and partial status are retained.
    try:
        descendants = _descendants(base, stacks, inputs)
    except (TemplateError, ResolveError, ValueError):
        descendants = {}
        valid = []
        for stack in stacks:
            try:
                descendants.update(_descendants(base, [stack], inputs))
            except (TemplateError, ResolveError, ValueError):
                continue
            valid.append(stack)
        if 1 < len(valid) < len(stacks):
            descendants = _descendants(base, valid, inputs)
    # A nested parent may select different grandchildren when run on its own.
    # Use its ancestor's full resolved tree, never the nested parent's defaults.
    nested: set[Path] = set()
    while descendants:
        roots = descendants.keys() - set().union(*descendants.values())
        if not roots:
            break  # Preserve cycles so the resolver can report them.
        for path in roots:
            nested.update(descendants.pop(path))
        for path in descendants.keys() & nested:
            del descendants[path]
    return nested


def _damaged_template(text: str) -> bool:
    # A truncated document can lose the last AWS:: marker. Restrict this fallback
    # to top-level Resources declarations and never construct YAML objects.
    if (
        "AWS::" in text
        or "Resources" not in text
        or not re.search(r"""(?m)^(?:[ 	]*[{][ 	]*)?["']?Resources["']?[ 	]*:""", text)
    ):
        return False
    try:
        yaml.compose(text, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError):
        return True
    return False


def file_skipped(file: str, reason: str) -> dict:
    return {"severity": "warning", "code": "IAC_FILE_SKIPPED", "scope": file, "reason": reason}


_HCL_WHITESPACE = re.compile(r"\s+|(?:#|//)[^\n]*|/\*.*?\*/", re.DOTALL)


def _has_hcl_input(text: str) -> bool:
    # Let the resolver handle unquoted block labels and malformed input. Only
    # whitespace and complete comments can be ignored without parsing HCL.
    offset = 0
    while match := _HCL_WHITESPACE.match(text, offset):
        offset = match.end()
    return offset < len(text)


def discover(base: Path, *, scope=("local", "main", "dev"), cfn_inputs=None) -> dict:
    diagnostics = []

    def directory_error(error: OSError):
        if isinstance(error, InterruptedError):
            raise error
        folder = Path(error.filename) if error.filename else base
        relative = folder.relative_to(base).as_posix() if folder.is_relative_to(base) else "."
        diagnostics.append(
            {"severity": "warning", "code": "IAC_SCAN_INCOMPLETE", "scope": relative}
        )

    candidates = set()
    modules = set()
    parents = set()
    exporters = set()
    for directory, dirs, files in base.walk(on_error=directory_error):
        dirs[:] = [
            d
            for d in dirs
            if d.lower() not in EXCLUDED_DIRS
            and not (directory / d).is_symlink()
            and not (directory / d).is_junction()
        ]
        for name in files:
            path = directory / name
            if path.suffix.lower() not in IAC_EXTENSIONS:
                continue
            relative = path.relative_to(base).as_posix()
            try:
                if path.is_symlink():
                    diagnostics.append(file_skipped(relative, "link"))
                    continue
                if not path.is_file():
                    diagnostics.append(file_skipped(relative, "read_error"))
                    continue
                if path.stat().st_size > MAX_FILE_BYTES:
                    diagnostics.append(file_skipped(relative, "size"))
                    continue
                text = path.read_text(encoding="utf-8-sig")
            except InterruptedError:
                raise
            except UnicodeError:
                diagnostics.append(file_skipped(relative, "encoding"))
                continue
            except OSError:
                diagnostics.append(file_skipped(relative, "read_error"))
                continue
            if path.suffix.lower() == ".tf":
                if not _has_hcl_input(text):
                    continue
                candidates.add(("terraform", directory))
                if path.name != "override.tf" and not path.name.endswith("_override.tf"):
                    for child in _module_sources(text):
                        target = Path(os.path.normpath(directory / child))
                        if target != directory:
                            modules.add(target)
            elif _damaged_template(text) or (
                "AWS::" in text
                and re.search(r'(?m)(?:^|[{,])\s*["\x27]?Resources["\x27]?\s*:', text)
            ):
                candidates.add(("cfn", path))
                if "AWS::CloudFormation::Stack" in text and "TemplateURL" in text:
                    parents.add(path)
                if "Export" in text:
                    exporters.add(path)
    roots = []
    stacks = []
    for kind, path in sorted(candidates):
        if kind == "terraform" and path in modules:
            continue
        rel = path.relative_to(base).as_posix()
        key = kind + hashlib.sha256(rel.encode()).hexdigest()[:12]
        roots.append({"id": key, "kind": kind, "path": rel})
        if kind == "cfn" and (path in parents or path in exporters):
            stacks.append(RootInput(root_id(scope, key), path))
    if parents and sum(root["kind"] == "cfn" for root in roots) > 1:
        nested = _nested_templates(base, stacks, cfn_inputs or {})
        roots = [r for r in roots if r["kind"] != "cfn" or base / r["path"] not in nested]
    return {"roots": roots, "diagnostics": diagnostics}
