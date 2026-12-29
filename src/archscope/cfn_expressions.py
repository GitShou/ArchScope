"""Static additions to the pinned evaluator. Keep its paths and reference identities."""

from dataclasses import replace

from template_diagram_generator.expressions import (
    EvaluationSite,
    ExpressionEvaluator,
    condition_of,
    literal,
    references,
)
from template_diagram_generator.models import ConditionState, ResolvedValue, ValueKind


class StaticExpressions(ExpressionEvaluator):
    def _boolean(self, key, arg, site, source):
        args = arg.sequence() or ()
        if key != "Fn::Or" or not 2 <= len(args) <= 10:
            return super()._boolean(key, arg, site, source)
        # A false operand cannot decide an OR while another operand is unknown.
        values = [self.evaluate(item, site.child(key, i)) for i, item in enumerate(args)]
        states = {condition_of(value) for value in values}
        if ConditionState.TRUE in states or states == {ConditionState.FALSE}:
            return ResolvedValue(
                ValueKind.LITERAL, ConditionState.TRUE in states, site.state, references(values)
            )
        hidden = any(v.kind == ValueKind.REDACTED for v in values)
        return ResolvedValue(
            ValueKind.REDACTED if hidden else ValueKind.UNKNOWN,
            state=site.state,
            reference_ids=references(values),
            reason="UNRESOLVED_CONDITION",
        )

    def _intrinsic(self, key, arg, site, source):
        if key != "Fn::Split":
            return super()._intrinsic(key, arg, site, source)
        args = arg.sequence()
        if not args or len(args) != 2 or not isinstance(args[0].value, str) or not args[0].value:
            return self._invalid(site, source)
        value = self.evaluate(args[1], site.child(key, 1))
        if value.kind in (ValueKind.UNKNOWN, ValueKind.REDACTED):
            return value
        if value.kind != ValueKind.LITERAL or not isinstance(value.value, str):
            return replace(self._invalid(site, source), reference_ids=value.reference_ids)
        delimiter = args[0].value
        # Keep empty fields for Fn::Select. Bound expansion before allocating the list.
        if value.value.count(delimiter) >= self.scope.options.max_expanded_nodes:
            self.scope.issue("SPLIT_LIMIT", "Split result exceeds the item limit.", site, source)
            return ResolvedValue(
                ValueKind.UNKNOWN,
                state=site.state,
                reference_ids=value.reference_ids,
                reason="SPLIT_LIMIT",
            )
        parts = tuple(literal(part, value.state) for part in value.value.split(delimiter))
        return ResolvedValue(ValueKind.ARRAY, parts, value.state, value.reference_ids)


def matching_scope(root, overrides):
    """A child override must not silently make a different deployment a local export."""
    return all(
        not overrides.get(key) or overrides[key] == getattr(root, key)
        for key in ("account_id", "region")
    )


def index_nested_exports(resolver, exporter_ids):
    """Only open export-bearing paths found in the previous local resolution pass."""
    for child_id in sorted(exporter_ids):
        root_id, *chain = child_id.split("/")
        scope = resolver.scopes[root_id]
        root = scope.root_input
        if not root.account_id or not root.region:
            continue
        for logical in chain:
            declaration = scope.resources.get(logical)
            if not declaration or not (scope := resolver._child(scope, logical, declaration)):
                break
            if not matching_scope(root, resolver.overrides.get(scope.id, {})):
                break
        else:
            for name, output in sorted(scope.outputs.items()):
                export = (output.mapping() or {}).get("Export")
                field = (export.mapping() or {}).get("Name") if export else None
                if not field:
                    continue
                path = ("Outputs", name)
                entity = f"{scope.id}@output/{name}"
                state = resolver._declaration_state(scope, output, path, entity)
                if state == ConditionState.FALSE:
                    continue
                site = EvaluationSite(scope.id, entity, (*path, "Export", "Name"), state)
                value = resolver.evaluator.evaluate(field, site)
                target = (root.account_id, root.region)
                if (
                    value.kind != ValueKind.LITERAL
                    or not isinstance(value.value, str)
                    or not value.value
                ):
                    resolver.issue(
                        "EXPORT_NAME_UNRESOLVED", "Export name is not static.", site, field.source
                    )
                    resolver.unknown_export_scopes.add(target)
                    continue
                resolver.exports.setdefault((*target, value.value), []).append(
                    (scope, name, output)
                )
