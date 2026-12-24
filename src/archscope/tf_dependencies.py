"""Supplement unresolved HCL expressions with block-level dependencies only."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import hcl2
from lark import Tree
from lark.exceptions import LarkError

from .jobs import file_facts


def label(tree):
    if tree.data == "identifier":
        return str(tree.children[0])
    if tree.data == "string" and len(tree.children) == 1:
        part = tree.children[0].children[0]
        if isinstance(part, str):
            return str(part)
    return ""


def traversal(tree):
    if not isinstance(tree, Tree):
        return ()
    if tree.data == "identifier":
        return (label(tree),)
    if tree.data == "expr_term" and len(tree.children) == 1:
        return traversal(tree.children[0])
    if tree.data in {
        "index_expr_term",
        "attr_splat_expr_term",
        "full_splat_expr_term",
        "get_attr_expr_term",
    }:
        base = traversal(tree.children[0])
        if not base:
            return ()
        step = tree.children[1]
        if step.data == "get_attr":
            return (*base, label(step.children[0]))
        return (
            *base,
            *(
                label(x.children[0])
                for x in step.children
                if isinstance(x, Tree) and x.data == "get_attr"
            ),
        )
    return ()


def symbols(expr, stack):
    for term in expr.iter_subtrees():
        if term.data not in {"get_attr_expr_term", "attr_splat_expr_term", "full_splat_expr_term"}:
            continue
        path = traversal(term)
        if len(path) < 2:
            continue
        first, name = path[:2]
        if first == "module" and len(path) >= 3:
            yield (stack + "/" + name, "output", path[2])
        elif first in {"local", "var"}:
            yield (stack, first, name)
        elif first not in {
            "module",
            "data",
            "each",
            "count",
            "path",
            "terraform",
            "self",
            "provider",
            "ephemeral",
        }:
            yield (stack, "resource", first + "." + name)


def shape(expr):
    """Keep cardinality only. Do not cache variable contents or for_each keys."""
    if not isinstance(expr, Tree):
        return None
    if expr.data == "expr_term" and len(expr.children) == 1:
        return shape(expr.children[0])
    if expr.data == "int_lit":
        digits = "".join(map(str, expr.children))
        if digits.isdecimal() and len(digits) < 10:
            return ("count", int(digits))
    if expr.data == "object":
        names = []
        for elem in expr.children:
            if not isinstance(elem, Tree) or elem.data == "new_line_or_comment":
                continue
            if elem.data != "object_elem":
                return None
            key = label(elem.children[0].children[0])
            if not key:
                return None
            names.append(key)
        if len(set(names)) == len(names):
            return ("for_each", len(names))
    if (
        expr.data == "function_call"
        and label(expr.children[0]) == "toset"
        and len(expr.children) == 2
    ):
        args = expr.children[1].children
        if (
            len(args) == 1
            and isinstance(args[0], Tree)
            and args[0].data == "expr_term"
            and isinstance(args[0].children[0], Tree)
            and args[0].children[0].data == "tuple"
        ):
            values = set()
            for x in args[0].children[0].children:
                if not isinstance(x, Tree) or x.data == "new_line_or_comment":
                    continue
                if x.data != "expr_term" or x.children[0].data != "string":
                    return None
                name = label(x.children[0])
                if not name or "\\" in name:
                    return None
                values.add(name)
            return ("for_each", len(values))
    if (
        expr.data == "get_attr_expr_term"
        and expr.children[0].data == "expr_term"
        and expr.children[0].children[0].data == "identifier"
    ):
        path = traversal(expr)
        if len(path) == 2 and path[0] == "var":
            return path
    return None


def var_shapes(folder, result):
    values = {}
    paths = [
        folder / "terraform.tfvars",
        folder / "terraform.tfvars.json",
        *sorted(
            [*folder.glob("*.auto.tfvars"), *folder.glob("*.auto.tfvars.json")],
            key=lambda p: p.name,
        ),
    ]
    for path in paths:
        try:
            if not path.exists():
                continue
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 4194304:
                raise ValueError
            text = path.read_text(encoding="utf-8-sig")
            if path.suffix == ".json":
                obj = json.loads(text)
                if not isinstance(obj, dict):
                    raise ValueError
                for key, v in obj.items():
                    values[key] = (
                        ("count", v)
                        if type(v) is int and 0 <= v < 10**9
                        else ("for_each", len(v))
                        if isinstance(v, dict)
                        else None
                    )
            else:
                for attr in hcl2.parses(text).children[0].children:
                    if attr.data == "attribute":
                        val = shape(attr.children[-1])
                        values[label(attr.children[0])] = val if val and val[0] != "var" else None
                    elif attr.data != "new_line_or_comment":
                        raise ValueError
        except InterruptedError:
            raise
        except (LarkError, ValueError, OSError, RecursionError):
            result["diagnostics"].append({"code": "TF_VARS_SKIPPED", "severity": "warning"})
            result["metadata"]["partial"] = True
            return {}
    return values


def declarations(tree, stack):
    for block in tree.children[0].children:
        if block.data != "block":
            continue
        parts = [label(x) for x in block.children if x.data in {"string", "identifier"}]
        if not all(parts):
            continue
        body = block.children[-1]
        for item in body.children:
            if item.data not in {"attribute", "block"}:
                continue
            field = label(item.children[0])
            match parts:
                case ["resource", kind, name]:
                    key = (stack, "resource", kind + "." + name)
                case ["locals"]:
                    key = (stack, "local", field)
                case ["module", name] if field not in {
                    "count",
                    "for_each",
                    "source",
                    "depends_on",
                    "providers",
                    "version",
                }:
                    key = (stack + "/" + name, "var", field)
                case ["output", name] if field == "value":
                    key = (stack, "output", name)
                case _:
                    continue
            cardinality = (
                shape(item.children[-1])
                if key[1] == "resource"
                and field in {"count", "for_each"}
                and item.data == "attribute"
                else None
            )
            yield key, field, item.meta.line, set(symbols(item, stack)), cardinality


def supplement(base: Path, graph, result) -> None:
    bindings: dict = defaultdict(set)
    uses = []
    contents: dict = {}
    for sid, stack in sorted(graph.stacks.items()):
        if (
            stack.input_format != "terraform"
            or stack.condition_state == "false"
            or stack.status in {"inactive", "unresolved"}
        ):
            continue
        folder = (base / stack.source.template).resolve()
        if not folder.is_relative_to(base):
            continue
        variables = var_shapes(folder, result) if "/" not in sid else {}
        for path in sorted(folder.glob("*.tf")):
            if (
                path.is_symlink()
                or path.name == "override.tf"
                or path.name.endswith("_override.tf")
            ):
                continue
            rel = path.relative_to(base).as_posix()
            try:
                if rel not in contents:
                    with path.open("rb") as f:
                        data = f.read(4194305)
                    if len(data) > 4194304:
                        raise ValueError
                    contents[rel] = data
                data = contents[rel]
                facts = file_facts(
                    ("tf", sid, hashlib.sha256(data).digest()),
                    lambda data=data, sid=sid: list(
                        declarations(
                            hcl2.parses(data.decode("utf-8-sig").replace("\r\n", "\n")), sid
                        )
                    ),
                )
                for key, field, line, refs, cardinality in facts:
                    if cardinality and cardinality[0] == "var":
                        cardinality = variables.get(cardinality[1])
                    if cardinality and cardinality[0] == field:
                        node = result["nodes"].get(sid + "#" + key[2])
                        if node is not None:
                            node["instance_count"] = cardinality[1]
                    if key[1] == "resource":
                        if refs:
                            uses.append((sid, key[2], field, line, refs, rel))
                    else:
                        bindings[key].update(refs)
            except InterruptedError:
                raise
            except (LarkError, ValueError, OSError, RecursionError):
                result["diagnostics"].append(
                    {"code": "TF_DEPENDENCY_SKIPPED", "scope": rel, "severity": "warning"}
                )
                result["metadata"]["partial"] = True
    nodes = result["nodes"]
    pairs = {(e["source_id"], e["target_id"]) for e in result["edges"]}
    for sid, name, field, line, refs, rel in uses:
        a = sid + "#" + name
        if a not in nodes or nodes[a]["state"] in ("false", "inactive"):
            continue
        seen: set[tuple] = set()
        pending = sorted(refs)
        while pending and len(seen) < 1024:
            target = pending.pop()
            if target in seen:
                continue
            seen.add(target)
            stack_id, category, address = target
            if category != "resource":
                pending.extend(sorted(bindings[target] - seen))
                continue
            b = stack_id + "#" + address
            if (
                a == b
                or b not in nodes
                or nodes[b]["state"] in ("false", "inactive")
                or (a, b) in pairs
            ):
                continue
            pairs.add((a, b))
            digest = hashlib.sha256(repr((a, b)).encode()).hexdigest()[:24]
            rid = "tf-expression-" + digest
            result["references"][rid] = {
                "id": rid,
                "source_entity": a,
                "source_stack_id": sid,
                "kind": "TERRAFORM_REFERENCE",
                "path": "/resource/" + name.replace(".", "/") + "/" + field,
                "source": {"template": rel, "line": line},
                "status": "conditional",
                "resolved_target_ids": [b],
                "direct_target_id": None,
                "trace": [],
            }
            result["edges"].append(
                {
                    "id": "edge-" + digest,
                    "kind": "DEPENDENCY",
                    "status": "conditional",
                    "source_id": a,
                    "target_id": b,
                    "rule_id": "terraform.expression",
                    "reference": rid,
                    "origin": "automatic",
                    "operation": None,
                    "evidence_ids": [],
                }
            )
