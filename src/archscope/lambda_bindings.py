"""Resolved Lambda environment references shared by confirmed and suggested calls."""


def environment_references(graph) -> dict[str, list]:
    """Index shared Lambda bindings, leaving confirmation and suggestions independent."""
    index: dict[str, list] = {
        r.id: []
        for r in graph.resources.values()
        if r.type == "AWS::Lambda::Function" and r.condition_state == "true"
    }
    if not index:
        return index
    for ref in graph.references.values():
        if (
            ref.source_entity in index
            and ref.status == "resolved"
            and len(ref.resolved_target_ids) == 1
            and (
                ref.path[-3:-1] == ("Environment", "Variables")
                or ref.path[-4:-1] == ("environment", 0, "variables")
            )
        ):
            index[ref.source_entity].append(ref)
    return index
