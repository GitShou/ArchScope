"""A bounded vocabulary for optional, read-only summaries on selected MCP cards."""

from collections import Counter, defaultdict

from .diagnostic_records import diagnostic_records

# Values are constants, never strings copied from a graph. Keep the number of
# possible buckets small enough for 200 cards in a single get_view response.
RULES = {
    "UNRESOLVED_REFERENCE": ("reference", "warning", "unresolved"),
    "REFERENCE_UNRESOLVED": ("reference", "warning", "unresolved"),
    "AMBIGUOUS_REFERENCE": ("reference", "warning", "ambiguous"),
    "UNSUPPORTED_RESOURCE_TYPE": ("reference", "info", "unsupported"),
    "INVALID_RESOURCE": ("reference", "important", "missing_input"),
    "WORKFLOW_TARGET_UNRESOLVED": ("reference", "info", "unresolved"),
    "TF_EXPRESSION_UNRESOLVED": ("terraform", "info", "unresolved"),
    "TERRAFORM_MODULE_UNAVAILABLE": ("terraform", "important", "missing_input"),
    "PARAMETER_MISSING": ("cloudformation", "warning", "missing_input"),
    "CFN_DYNAMIC_UNRESOLVED": ("cloudformation", "warning", "unresolved"),
    "CFN_DYNAMIC_AMBIGUOUS": ("cloudformation", "warning", "ambiguous"),
    "CFN_STARTUP_UNRESOLVED": ("cloudformation", "warning", "unresolved"),
    "CFN_STARTUP_AMBIGUOUS": ("cloudformation", "warning", "ambiguous"),
    "SOURCE_UNSUPPORTED": ("source", "info", "unsupported"),
    "APPLICATION_LIMIT": ("source", "warning", "limit"),
    "NETWORK_RULE_OWNER_UNRESOLVED": ("network", "info", "unresolved"),
    "NETWORK_ROUTES_LIMIT": ("network", "warning", "limit"),
    "NETWORK_RULE_LIMIT": ("network", "warning", "limit"),
    "AI_CONFLICT": ("ai", "info", "conflict"),
}
_TF_REASONS = {
    "cycle": "cycle",
    "expansion_limit": "limit",
    "evaluation_limit": "limit",
    "missing_variable": "missing_input",
    "missing_local": "missing_input",
    "missing_output": "missing_input",
    "missing_resource": "missing_input",
    "module_unavailable": "missing_input",
    "unsupported_function": "unsupported",
    "unsupported_expression": "unsupported",
    "conflicting_iteration": "conflict",
}
# For other diagnostics scope can be a filename, service, repository or prose.
_NODE_SCOPE = {
    "TF_EXPRESSION_UNRESOLVED",
    "CFN_DYNAMIC_UNRESOLVED",
    "CFN_DYNAMIC_AMBIGUOUS",
    "CFN_STARTUP_UNRESOLVED",
    "CFN_STARTUP_AMBIGUOUS",
}


def selected_diagnostics(graph: dict, selection: set[str]) -> dict[str, list[dict]]:
    """Never expand groups, module instances, hidden cards or external annotations."""
    selected = selection.intersection(graph["nodes"])
    counts: dict[str, Counter] = defaultdict(Counter)
    for row in diagnostic_records(graph):
        code = row["code"]
        if code not in RULES:
            continue
        node = row.get("entity_id") or (row.get("scope") if code in _NODE_SCOPE else None)
        if node not in selected:
            continue
        category, severity, reason = RULES[code]
        if code == "TF_EXPRESSION_UNRESOLVED":
            reason = _TF_REASONS.get(row.get("reason") or "", reason)
        if code == "REFERENCE_UNRESOLVED" and row.get("reason") == "ambiguous":
            reason = "ambiguous"
        counts[node][category, severity, reason] += row.get("count", 1)

    # A conflict is a relationship. All of its potential endpoints must be in
    # scope, and a reviewed conflict must not be presented as outstanding.
    conflicts: dict[str, list[dict]] = defaultdict(list)
    for item in graph.get("inferred", []):
        key = item.get("conflict")
        if isinstance(key, str) and key:
            conflicts[key].append(item)
    for group in conflicts.values():
        if all(
            not item.get("conflict_resolved")
            and item.get("from") in selected
            and item.get("to") in selected
            for item in group
        ):
            counts[group[0]["from"]][RULES["AI_CONFLICT"]] += 1

    return {
        node: [
            {"category": category, "severity": severity, "reason": reason, "count": total}
            for (category, severity, reason), total in sorted(buckets.items())
        ]
        for node, buckets in counts.items()
    }
