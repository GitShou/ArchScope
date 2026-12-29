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
from .input_files import EXCLUDED_DIRS, MAX_FILE_BYTES, iac_candidate

MAX_NON_TEMPLATES = 4096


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


def _fields(node) -> dict:
    if not isinstance(node, yaml.MappingNode):
        return {}
    return {k.value: v for k, v in node.value if isinstance(k, yaml.ScalarNode)}


def _template(text: str, path: str, diagnostics: list) -> tuple[bool, bool] | None:
    """Return parent/exporter flags for a root candidate. Never construct YAML tags."""
    # Quickly skip unrelated config files. Escapes can also appear in keys.
    if not any(t in text for t in ("Resources", "AWSTemplateFormatVersion", "\\u", "\\x", "\\U")):
        return None
    try:
        fields = _fields(yaml.compose(text, Loader=yaml.BaseLoader))
    except (yaml.YAMLError, RecursionError, ValueError):
        if re.search(r"""(?m)^(?:[ \t]*[{][ \t]*)?["']?Resources["']?[ \t]*:""", text):
            # Pass malformed templates to the normal ROOT_SKIPPED path.
            return False, False
        if "AWSTemplateFormatVersion" in text:
            diagnostics.append(file_skipped(path, "invalid_template"))
        return None
    versioned = "AWSTemplateFormatVersion" in fields
    if "Resources" not in fields:
        if versioned:
            diagnostics.append(file_skipped(path, "invalid_template"))
        return None
    types = {
        kind.value
        for resource in _fields(fields["Resources"]).values()
        if isinstance(kind := _fields(resource).get("Type"), yaml.ScalarNode)
    }
    # Keep broken declarations in the resolver if the document still has a
    # CloudFormation marker. Other formats may have a Resources key, too.
    if not (versioned or any("::" in kind for kind in types) or "AWS::" in text):
        return None
    return "AWS::CloudFormation::Stack" in types, "Outputs" in fields


def template_digest(path: str) -> str:
    return hashlib.sha256(os.path.normcase(path).encode()).hexdigest()[:24]


def lost_template(before: dict, after: dict) -> bool:
    """Compare saved facts only. Never reopen a path from a historical graph."""
    fingerprints = after.get("non_templates")
    if not fingerprints:
        return False
    if not isinstance(fingerprints, dict):
        return True
    ignored = {}
    for repo, keys in fingerprints.items():
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            return True
        ignored[repo] = set(keys)
    for name in set(before.get("templates", [])) - set(after.get("templates", [])):
        if before.get("repositories"):
            repo, _, path = name.partition("/")
        else:
            repo, path = before.get("scope", {}).get("repository"), name
        if (
            repo in ignored
            and Path(path).suffix.lower() in {".yaml", ".yml", ".json"}
            and ("*" in ignored[repo] or template_digest(path) in ignored[repo])
        ):
            return True
    return False


def _module_roots(modules: dict[Path, set[Path]], base: Path, diagnostics: list) -> set[Path]:
    # A cycle can have no root and can also hide downstream dependencies.
    # Reachable cycles remain the resolver's responsibility.
    roots = modules.keys() - {path for deps in modules.values() for path in deps}
    unseen = set(modules)
    pending = list(roots)
    while pending:
        path = pending.pop()
        if path in unseen:
            unseen.remove(path)
            pending.extend(modules[path])
    for path in sorted(unseen):
        relative = path.relative_to(base).as_posix()
        diagnostics.append(
            {
                "severity": "error",
                "code": "TF_MODULE_UNREACHABLE",
                "scope": relative,
                "file": relative,
                "reason": "cycle",
            }
        )
    return roots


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
    modules: dict[Path, set[Path]] = {}
    non_templates: list[str] = []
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
            if not iac_candidate(path):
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
                children = modules.setdefault(directory, set())
                if path.name != "override.tf" and not path.name.endswith("_override.tf"):
                    for child in _module_sources(text):
                        target = Path(os.path.normpath(directory / child))
                        if target != directory:
                            children.add(target)
            else:
                flags = _template(text, relative, diagnostics)
                if flags is None:
                    # A former root may have been truncated beyond recognition.
                    # Keep only bounded path fingerprints for future comparisons.
                    if len(non_templates) <= MAX_NON_TEMPLATES:
                        non_templates.append(template_digest(relative))
                    continue
                parent, exporter = flags
                candidates.add(("cfn", path))
                if parent:
                    parents.add(path)
                if exporter:
                    exporters.add(path)
    candidates.update(("terraform", path) for path in _module_roots(modules, base, diagnostics))
    roots = []
    stacks = []
    for kind, path in sorted(candidates):
        rel = path.relative_to(base).as_posix()
        key = kind + hashlib.sha256(rel.encode()).hexdigest()[:12]
        roots.append({"id": key, "kind": kind, "path": rel})
        if kind == "cfn" and (path in parents or path in exporters):
            stacks.append(RootInput(root_id(scope, key), path))
    if parents and sum(root["kind"] == "cfn" for root in roots) > 1:
        nested = _nested_templates(base, stacks, cfn_inputs or {})
        roots = [r for r in roots if r["kind"] != "cfn" or base / r["path"] not in nested]
    return {
        "roots": roots,
        "diagnostics": diagnostics,
        "non_templates": sorted(non_templates)
        if len(non_templates) <= MAX_NON_TEMPLATES
        else ["*"],
    }
