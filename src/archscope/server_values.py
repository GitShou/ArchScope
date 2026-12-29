"""Shared JS/TS syntax accessors and values for local symbol and operation analysis."""

from dataclasses import dataclass
from typing import Any

from tree_sitter import Node


def field(node, key):
    return node.child_by_field_name(key) if node else None


def text(node):
    return node.text.decode() if node and node.end_byte - node.start_byte <= 1024 else ""


def arguments(node):
    args = field(node, "arguments")
    return [n for n in args.named_children if n.type != "comment"] if args else []


def string(node):
    # No interpolation or interpretation of escapes.
    if (
        node
        and node.type in ("string", "template_string")
        and all(child.type in {"string_fragment", "comment"} for child in node.named_children)
    ):
        return text(node)[1:-1]
    return None


def property_name(node):
    return text(field(node, "property")) or string(field(node, "index")) or ""


def object_property(obj, key):
    if not obj:
        return
    for part in reversed(obj.named_children):
        if part.type == "spread_element":
            return
        if part.type == "shorthand_property_identifier" and text(part) == key:
            return part
        name = field(part, "key") or field(part, "name")
        if name and name.type == "computed_property_name":
            return
        if name and (string(name) or text(name)) == key:
            return part if part.type == "method_definition" else field(part, "value")


@dataclass(frozen=True, slots=True)
class Value:
    kind: str
    name: str = ""
    extra: str = ""
    module: Any = None
    node: Node | None = None
    env: str = ""


UNKNOWN = Value("unknown")
