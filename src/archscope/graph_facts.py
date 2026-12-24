"""Comparable node and relationship facts for both history and CI reports."""

import json


def facts(graph):
    nodes = graph["nodes"]
    result = {
        ("resource", key): json.dumps(
            [node["type"], node.get("state"), node.get("expected", {})], sort_keys=True
        )
        for key, node in nodes.items()
    }
    for edge in graph["edges"]:
        result[
            (edge["kind"], edge["source_id"], edge["target_id"], edge.get("operation") or "")
        ] = edge["status"]
    for op in graph["code_operations"]:
        result[("code", op["from"], op["to"], op["operation"])] = op["kind"]
    return result
