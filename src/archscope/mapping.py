"""Conservative joins: manual pins > scoped CloudFormation / plan > unique explicit names."""

import hashlib
import json
import re
from collections import Counter, defaultdict

_INDEX = re.compile(r'\[(?:0|[1-9][0-9]*|"(?:[^"\\\r\n]|\\.)*")\]')
_IDENT = r"[A-Za-z_][\w-]*"
_ADDRESS = re.compile(
    rf"(?:module\.{_IDENT}(?:{_INDEX.pattern})?\.)*aws_[\w-]+\.{_IDENT}(?:{_INDEX.pattern})?"
)
_MODULE = re.compile(
    rf"module\.{_IDENT}(?:{_INDEX.pattern})?(?:\.module\.{_IDENT}(?:{_INDEX.pattern})?)*"
)


def subscript(index):
    return "[" + json.dumps(index, ensure_ascii=True) + "]"


def instance_id(block_id: str, address: str) -> str:
    # Never expose module or for_each key strings from tfvars in the public graph.
    return block_id + "@tf-" + hashlib.sha256(address.encode()).hexdigest()[:24]


def _canonical(address: str, pattern=_ADDRESS):
    if not isinstance(address, str) or len(address) > 4096 or not pattern.fullmatch(address):
        raise ValueError("invalid resource address")
    return _INDEX.sub(lambda match: subscript(json.loads(match[0][1:-1])), address)


def block_address(node):
    logical = node.get("logical_id", "")
    if not node.get("input_type") or node["input_type"] != logical.partition(".")[0]:
        return None
    modules = node.get("stack_id", "").split("/")[1:]
    return "".join("module." + part + "." for part in modules) + logical


def instances(nodes, mapping, plan):
    """Project indexed Plan IDs onto unique blocks for comparison only."""
    grouped = defaultdict(list)
    canonical_ids = {}
    ambiguous = set()
    for address, value in sorted((plan or {}).items()):
        if not value or len(address) > 4096 or "[" not in address:
            continue
        try:
            canonical = _canonical(address)
        except ValueError:
            continue
        if canonical in canonical_ids and canonical_ids[canonical] != value:
            ambiguous.add(canonical)
        canonical_ids[canonical] = value
    for canonical, value in canonical_ids.items():
        if canonical not in ambiguous:
            block = _INDEX.sub("", canonical)
            grouped[block].append((canonical, value))
    counts = Counter(block_address(n) for n in nodes.values())
    result = {}
    owners = {}
    pins = dict(mapping)
    for key, node in nodes.items():
        block = block_address(node)
        if (
            not block
            or block not in grouped
            or counts[block] != 1
            or block in plan
            or key in mapping
            or node.get("state") in ("false", "inactive")
        ):
            result[key] = node
            continue
        expanded = {row["id"]: row["index"] for row in node.get("tf_instances", [])}
        for i, (address, value) in enumerate(grouped[block]):
            virtual = (key, i)
            owners[virtual] = key
            ident = instance_id(key, address)
            result[virtual] = dict(node, tf_instance_id=ident) if ident in expanded else node
            pins[virtual] = value
    return result, pins, owners


def plan_hints(plan):
    hints = {}
    ambiguous = set()

    def visit(module, prefix="", depth=0):
        if depth > 64:
            raise ValueError("module depth")
        if module.get("address"):
            path = _canonical(module["address"], _MODULE) + "."
            if prefix and not path.startswith(prefix):
                if _INDEX.sub("", path).count("module.") != 1:
                    raise ValueError("module path mismatch")
                path = prefix + path
            prefix = path
        for r in module.get("resources", []):
            if r.get("mode") != "managed" or not r.get("type", "").startswith("aws_"):
                continue
            values = r.get("values") or {}
            secret = r.get("sensitive_values") or {}
            if not isinstance(secret, dict):
                continue
            for field in ("arn", "id"):
                value = values.get(field)
                if isinstance(value, str) and value and not secret.get(field):
                    address = _canonical(r.get("address"))
                    if prefix and not address.startswith("module."):
                        address = prefix + address
                    if (
                        not address.startswith(prefix)
                        or not _INDEX.sub("", address).split(".")[-2] == r["type"]
                    ):
                        raise ValueError("invalid resource address")
                    if address in hints and hints[address] != value:
                        ambiguous.add(address)
                    hints[address] = value
                    break
        for child in module.get("child_modules", []):
            visit(child, prefix, depth + 1)

    visit(plan["planned_values"]["root_module"])
    return {k: v for k, v in hints.items() if k not in ambiguous}


def normalize_inventory(snapshot: dict, conflicts: set[tuple[str, str]] | None = None) -> None:
    """A snapshot covers one account/region. Never pick a winner across inconsistent pages."""
    unique: dict[tuple[str, str], dict | None] = {}
    for item in snapshot["items"]:
        kind = item["type"]
        key = kind, item["id"]
        # A later DescribeServices batch can invalidate an earlier page.
        if conflicts and key in conflicts:
            continue
        previous = unique.setdefault(key, item)
        if previous is not item and previous != item:
            unique[key] = None
            if snapshot["coverage"].get(kind) == "complete":
                snapshot["coverage"][kind] = "conflicting_items"
    if len(unique) != len(snapshot["items"]):
        snapshot["items"] = [item for item in unique.values() if item is not None]


def correlate(nodes, snapshot, mapping, bindings=None, plan=None, owners=None):
    normalize_inventory(snapshot)
    index = defaultdict(list)
    tags = defaultdict(list)
    for item in snapshot["items"]:
        kind = item["type"]
        for v in {item["id"], item.get("arn")}:
            if v:
                index[kind, v].append(item)
        for k, v in item.get("tags", {}).items():
            if k in {"Name", "aws:cloudformation:logical-id"}:
                tags[kind, v].append(item["id"])
    counts = Counter(block_address(n) for n in nodes.values())
    pairs = {}
    for key, n in nodes.items():
        kind = n["type"]
        logical = n.get("logical_id", "")
        stack = (bindings or {}).get(n.get("stack_id"))
        deployed = snapshot.get("stacks", {}).get(stack, {})
        resource = deployed.get(logical)
        conflict = logical in deployed and resource is None
        block = block_address(n)
        hint = (plan or {}).get(block)
        identity = mapping.get(key)
        via = "plan" if owners and key in owners else "manual" if identity else None
        if not identity and not conflict and n.get("state", "true") == "true":
            if resource and resource[0] == kind:
                identity, via = resource[1], "stack"
            elif hint and block and counts[block] == 1:
                identity, via = hint, "plan"
            elif n.get("physical_name") and (kind, n["physical_name"]) in index:
                identity, via = n["physical_name"], "name"
        matches = index[kind, identity]
        actual = matches[0] if len(matches) == 1 else None
        pairs[key] = (identity, via, actual, sorted(set(tags[kind, logical])))
    claimed = Counter((i["type"], i["id"]) for _, _, i, _ in pairs.values() if i)
    used = set()
    for key, (identity, via, i, candidates) in pairs.items():
        if i and via != "manual" and claimed[i["type"], i["id"]] > 1:
            candidates.append(i["id"])
            identity, via, i = None, None, None
        if i:
            used.add((i["type"], i["id"]))
        yield key, identity, via, i, candidates
    snapshot["unmanaged_candidates"] = [
        {"type": i["type"], "id": i["id"]}
        for i in snapshot["items"]
        if (i["type"], i["id"]) not in used
    ]
