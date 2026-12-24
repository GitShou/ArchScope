"""Normalize local IaC properties for analysis. Never publish raw property dictionaries."""

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Target:
    id: str
    attribute: str | None = None


def key(name: str) -> str:
    return name.lower().replace("_", "")


def properties(resource) -> dict[str, Any]:
    """Normalize CFN/TF spellings, retaining direct references and rejecting opaque expressions."""

    def convert(node, raw=False, depth=0, preserve_names=False):
        if depth > 48:
            return None
        if not raw and getattr(node, "state", "true") != "true":
            return None
        value = getattr(node, "value", node)
        if hasattr(value, "resource_id"):
            return Target(value.resource_id, getattr(value, "attribute", None))
        if isinstance(value, dict):
            return {
                (k if preserve_names else key(k)): convert(
                    v, raw, depth + 1, not preserve_names and key(k) == "states"
                )
                for k, v in value.items()
                if isinstance(k, str)
            }
        if isinstance(value, (tuple, list)):
            return [convert(v, raw, depth + 1) for v in value]
        if isinstance(value, str):
            if raw and (match := re.fullmatch(r"\$\{(aws_\w+\.[\w-]+)\.(\w+)\}", value)):
                return Target(resource.stack_id + "#" + match[1], match[2])
            if any(x in value for x in ("\x00", "\x24{", "%{", "{{resolve:")):
                return None
        return value if isinstance(value, (str, int, float, bool)) else None

    resolved = convert(resource.evaluated_properties)
    result = resolved if isinstance(resolved, dict) else {}
    if resource.input_type and isinstance(resource.properties.value, dict):
        for k, v in resource.properties.value.items():
            if key(k) not in result:
                result[key(k)] = convert(v, True)
    return result
