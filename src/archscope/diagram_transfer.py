"""Project a saved diagram onto a different immutable run without guessing identities."""

import hashlib
import json
import re
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

# Every value is a TRAFFIC hop collapsed by physicalView(). Only target groups
# also supply forwarding evidence through target registration references.
_RELAY_TYPES: dict[str, str] = json.loads(
    Path(__file__).with_name("physical_relays.json").read_text(encoding="utf-8")
)
_TARGET_GROUP = _RELAY_TYPES["targetGroup"]
_RELAYS = frozenset(_RELAY_TYPES.values())


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _forward(nodes, ref, a, b):
    src, dst = nodes.get(a), nodes.get(b)
    if not src or not dst or "false" in (src.get("state"), dst.get("state")):
        return 0
    if ref.get("status") not in {"resolved", "conditional"} or len(ref["resolved_target_ids"]) != 1:
        return 0
    path = ref.get("path", "")
    if not isinstance(path, str):
        return 0
    if (
        src["type"] == _TARGET_GROUP
        and dst["type"]
        in {
            "AWS::EC2::Instance",
            "AWS::Lambda::Function",
            "AWS::ElasticLoadBalancingV2::LoadBalancer",
        }
        and re.search(r"/Targets/\d+/Id$", path)
    ):
        return 1
    if (
        dst["type"] == _TARGET_GROUP
        and src["type"] == "AWS::AutoScaling::AutoScalingGroup"
        and re.search(r"/(TargetGroupARNs|target_group_arns)(/\d+)?$", path)
    ):
        return -1
    return 0


def _physical(nodes, traffic, links):
    """Fold directed relay paths once per hop, in both directions. Stop at real cards."""
    relays = {i for i, n in nodes.items() if n["type"] in _RELAYS}
    uncertain = set()
    if not relays:
        return uncertain
    for reverse in (False, True):
        steps = defaultdict(list)
        order = TopologicalSorter()
        for x, y, proof in traffic:
            a, b = (y, x) if reverse else (x, y)
            steps[a].append((b, proof))
            if b in relays:
                order.add(b)
                if a in relays:
                    order.add(a, b)
        # Cyclic chains do not prove a unique destination. Keep unrelated DAGs.
        try:
            order.prepare()
        except CycleError:
            pass
        paths = {}
        while order.is_active():
            batch = order.get_ready()
            for i in batch:
                node = nodes[i]
                onward = sorted((b, d, paths.get(b)) for b, d in steps[i])
                paths[i] = _digest(
                    [i, node["type"], node.get("logical_id"), node.get("state"), onward]
                )
            order.done(*batch)
        for start, hops in steps.items():
            for dest, proof in hops:
                if dest in paths:
                    links[start].append(_digest([reverse, proof, paths[dest]]))
                elif dest in relays:
                    uncertain.add(start)
    return uncertain


def _relations(graph, nodes, members):
    links = defaultdict(list)
    traffic = []
    pairs = {
        (e["source_id"], e["target_id"]): e["tf_pairs"]
        for e in graph.get("edges", ())
        if "tf_pairs" in e
    }

    def include(a, b, digest, direction, known=None, *, single=False):
        if not isinstance(a, str) or not isinstance(b, str):
            return
        if a not in members and b not in members:
            ends = [(a, b)]
        else:
            left, right = members.get(a, {a}), members.get(b, {b})
            if single and (len(left) != 1 or len(right) != 1):
                return
            if known is None:
                known = pairs.get((a, b))
            if known is None:
                if len(left) != 1 or len(right) != 1:
                    return
                ends = [(next(iter(left)), next(iter(right)))]
            else:
                ends = [
                    (p["from"], p["to"]) for p in known if p["from"] in left and p["to"] in right
                ]
        for x, y in ends:
            proof = digest if (x, y) == (a, b) else _digest([digest, x, y])
            if direction:
                # A changed endpoint can disappear from the physical view even
                # when the original TRAFFIC record still contains the same IDs.
                shape = [
                    [nodes.get(i, {}).get(k) for k in ("type", "state", "repository", "stack_id")]
                    for i in (x, y)
                ]
                proof = _digest([proof, shape])
            links[x].append(proof)
            links[y].append(proof)
            if direction:
                traffic.append((x, y, proof) if direction > 0 else (y, x, proof))

    for kind, rows in (
        ("static", graph.get("edges", ())),
        ("operation", graph.get("code_operations", ())),
        ("inference", graph.get("inferred", ())),
    ):
        for edge in rows:
            a, b = (
                (edge.get("source_id"), edge.get("target_id"))
                if kind == "static"
                else (edge.get("from"), edge.get("to"))
            )
            flow = (
                edge.get("kind") == "TRAFFIC"
                and edge.get("status") != "inactive"
                and kind == "static"
            )
            evidence = edge
            if (a in members or b in members) and "tf_pairs" in edge:
                evidence = {k: v for k, v in edge.items() if k != "tf_pairs"}
            include(
                a,
                b,
                _digest((kind, evidence)),
                int(flow),
                edge.get("tf_pairs"),
                single=kind != "static",
            )
    for key, ref in (graph.get("references") or {}).items():
        a = ref.get("source_entity")
        digest = _digest(("reference", key, ref))
        targets = ref.get("resolved_target_ids") or []
        if not targets:
            for i in members.get(a, {a}):
                links[i].append(digest)
        for b in targets:
            include(a, b, digest, _forward(graph["nodes"], ref, a, b))
    return links, _physical(nodes, traffic, links)


def identities(graph, repository="", instances=False):
    """Record stable ownership and incident evidence, not copied source text or notes."""
    members = {
        key: {entry["id"] for entry in n["tf_instances"]}
        for key, n in graph["nodes"].items()
        if instances and isinstance(n.get("tf_instances"), list)
    }
    expanded = {i: n for key, n in graph["nodes"].items() for i in members.get(key, {key})}
    links, uncertain = _relations(graph, expanded, members)
    nodes = {}
    for key, node in graph["nodes"].items():
        if repository and node.get("repository") != repository:
            continue
        source = node.get("source") or {}
        record = {
            "node": key,
            "type": node["type"],
            "repository": node.get("repository"),
            "stack_id": node.get("stack_id"),
            "logical_id": node.get("logical_id"),
            "template": source.get("template"),
            "state": node.get("state"),
        }
        entries = node.get("tf_instances") if instances else None
        for entry in entries if entries is not None else [{"id": key}]:
            identity = entry["id"]
            if identity in nodes:
                nodes[identity]["ambiguous"] = True
            else:
                # The ordinal is presentation-only. Terraform instance IDs already
                # encode the stable count/for_each address.
                nodes[identity] = {**record, "relations": _digest(sorted(links[identity]))}
                if identity in uncertain:
                    nodes[identity]["cycle"] = True
    return nodes


def _candidates(nodes, ids):
    groups = defaultdict(list)
    for i in sorted(ids):
        n = nodes[i]
        groups[(n["repository"], n["stack_id"], n["type"], n["template"])].append(i)
    return groups


def _changes(previous, following, saved, add):
    """Possible renames and splits are review hints only, never substitute targets."""
    missing = _candidates(previous, previous.keys() - following.keys())
    fresh = _candidates(following, following.keys() - previous.keys())
    for key, rows in missing.items():
        alternatives = fresh.get(key, [])
        if not alternatives:
            status, reason = "removed", "対象が見つかりません"
        elif len(rows) == len(alternatives) == 1:
            status, reason = (
                "renamed",
                "同じ所属と種別に新しい識別子があります。改名候補を確認してください",
            )
        elif len(rows) == 1:
            status, reason = "split", "複数の新規対象への分割候補があります"
        elif len(alternatives) == 1:
            status, reason = "merged", "複数の旧対象からの統合候補があります"
        else:
            status, reason = "ambiguous", "対応候補が複数あります"
        for i in rows:
            add(i, status, reason, alternatives[:20])
    for i in sorted(following.keys() - previous.keys()):
        add(i, "added", "新規の対象です。用途を確認してください")
    stable = set()
    for i in sorted(previous.keys() & following.keys()):
        a, b = previous[i], following[i]
        if a.get("cycle") or b.get("cycle"):
            add(i, "held", "中継経路に循環があり、接続先を確認できません")
        elif a.get("ambiguous") or b.get("ambiguous"):
            add(i, "ambiguous", "同じ識別子の候補が複数あります")
        elif a["logical_id"] != b["logical_id"]:
            add(i, "renamed", "論理名が変わりました", [i])
        elif a != b or saved.get(i, a) != a:
            add(i, "changed", "種別、所属、状態または関係の根拠が変わりました")
        else:
            stable.add(i)
    return stable


def edited_nodes(data, roles):
    """All nodes involved in a free-form edit, including indirect group members."""
    touched = (
        set(roles)
        | set(data.get("hidden", []))
        | set(data.get("pins", {}))
        | set(data.get("external", {}))
    )
    for pins in data.get("levels", {}).values():
        touched.update(pins)
    for edge in data.get("added", []):
        touched.update((edge["a"], edge["b"]))
    for group in data.get("groups", []):
        touched.add(group["id"])
        touched.update(group["members"])
    return touched


def transfer(
    old: dict,
    new: dict,
    edit: dict | None,
    notes: dict,
    repository: str = "",
    instances: bool = False,
) -> tuple[dict, dict]:
    """Keep complete groups and dependent placements together. Never mutate the source."""
    previous = identities(old, repository, instances)
    following = identities(new, repository, instances)
    changes = []
    reported = set()

    def add(i, status, reason, candidates=None):
        changes.append(
            {"id": i, "status": status, "reason": reason, "candidates": candidates or []}
        )
        reported.add(i)

    data = edit or {}
    roles = notes.get("roles", {})
    intents = notes.get("intents", [])
    partial = any(g.get("metadata", {}).get("partial") for g in (old, new))
    if partial:
        add("", "partial", "一部の解析が未完了です。追加・消失の判定と引き継ぎを保留しました")
        stable = set()
    else:
        stable = _changes(previous, following, notes.get("evidence", {}), add)
    groups = data.get("groups", [])
    touched = edited_nodes(data, roles)
    peers = defaultdict(set)

    def together(ids):
        if ids:
            head = ids[0]
            touched.update(ids)
            peers[head].update(ids)
            for i in ids:
                peers[i].add(head)

    for group in groups:
        together([group["id"], *group["members"]])
        if not partial and group["id"] not in following:
            stable.add(group["id"])
    for entry in intents:
        for operation in entry["operations"]:
            together(operation["ids"] + ([operation["id"]] if "id" in operation else []))
    pending = list(touched - stable)
    while pending:
        for i in peers[pending.pop()]:
            if i in stable:
                stable.remove(i)
                pending.append(i)
    for i in sorted(touched):
        if i in stable:
            add(i, "applied", "同じ対象と関係の根拠を確認しました")
        elif i not in reported:
            add(i, "held", "関連する対象または根拠を確認できません")
    # Mute keys may describe combined display lines rather than source edges.
    if data.get("muted"):
        add("", "held", "非表示にした線は再解析後の接続を確認してください")

    def keep(mapping):
        return {i: v for i, v in mapping.items() if i in stable}

    result = {
        "pins": keep(data.get("pins", {})),
        "levels": {k: keep(p) for k, p in data.get("levels", {}).items()},
        "groups": [g for g in groups if g["id"] in stable],
        "hidden": [i for i in data.get("hidden", []) if i in stable],
        "external": {},
        "muted": [],
        "added": [e for e in data.get("added", []) if {e["a"], e["b"]} <= stable],
    }
    retained = []
    for entry in intents:
        operations = [op for op in entry["operations"] if set(op["ids"]) <= stable]
        if operations:
            retained.append(
                {
                    **entry,
                    "operations": operations,
                    "targets": [i for i in entry["targets"] if i in stable],
                }
            )
    return result, {
        "roles": keep(roles),
        "intents": retained,
        "changes": changes,
        "evidence": {i: following[i] for i in touched & stable & following.keys()},
    }
