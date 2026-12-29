"""Adapters for private resolver hooks in the pinned IaC dependency.

Keep parser reuse separate from cloud deployment decisions. The loader and
expression evaluator extend public classes. Test the hook signatures and
resolved output before updating the pinned revision.
"""

import re
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

from template_diagram_generator.expressions import literal
from template_diagram_generator.models import AstNode, ReferenceKind, ResolvedValue, ValueKind
from template_diagram_generator.resolver import _Resolver
from template_diagram_generator.terraform import _TerraformResolver

from .analysis_cache import current
from .cfn_expressions import StaticExpressions, index_nested_exports, matching_scope
from .iac_cache import MAX_SOURCE, cached_sections


def sensitive_parameter(name: str) -> bool:
    return bool(
        re.search(
            r"secret|password|passwd|token|privatekey|accesskey|apikey|credential",
            name,
            re.IGNORECASE,
        )
    )


class StackResolver(_Resolver):
    """The pinned resolver only accepts overrides on roots. Keep sibling instances distinct."""

    def __init__(self, options, loader, overrides, exporter_ids=()):
        super().__init__(options, loader)
        self.overrides = overrides
        self.exporter_ids = exporter_ids
        self.evaluator = StaticExpressions(self)

    def _index_exports(self):
        super()._index_exports()
        index_nested_exports(self, self.exporter_ids)

    def import_value(self, site, source, name):
        root = self.scopes[site.stack_id.partition("/")[0]].root_input
        scope_id = site.stack_id
        while "/" in scope_id:
            if not matching_scope(root, self.overrides.get(scope_id, {})):
                self.issue("IMPORT_SCOPE_UNKNOWN", "Inconsistent stack scope.", site, source)
                return self._record_reference(
                    site,
                    source,
                    ReferenceKind.IMPORT_VALUE,
                    None,
                    None,
                    ResolvedValue(
                        ValueKind.UNKNOWN,
                        state=site.state,
                        reference_ids=name.reference_ids,
                        reason="IMPORT_SCOPE_UNKNOWN",
                    ),
                )
            scope_id = scope_id.rpartition("/")[0]
        return super().import_value(site, source, name)

    def _parameter_value(self, scope, name, declaration, site):
        # Apply the same boundary as the settings form to nested inputs and defaults.
        if sensitive_parameter(name):
            return ResolvedValue(ValueKind.REDACTED, state=site.state, reason="SENSITIVE_PARAMETER")
        return super()._parameter_value(scope, name, declaration, site)

    def _passed_parameter(self, scope, name):
        if scope.parent_id:
            values = self.overrides.get(scope.id, {}).get("parameters", {})
            if name in values:
                return literal(values[name], scope.state)
        return super()._passed_parameter(scope, name)

    def _target(self, scope, name, kind, attribute, site, source):
        if (
            scope.parent_id
            and attribute is None
            and kind not in (ReferenceKind.CONDITION, ReferenceKind.DEPENDS_ON)
        ):
            key = {
                "AWS::StackName": "stack_name",
                "AWS::Region": "region",
                "AWS::AccountId": "account_id",
            }.get(name)
            if key and (value := self.overrides.get(scope.id, {}).get(key)):
                return name, literal(value)
        return super()._target(scope, name, kind, attribute, site, source)


@dataclass(frozen=True)
class _Input:
    """Bind the parser to the exact bytes hashed, including across concurrent edits."""

    path: Path
    data: bytes

    def resolve(self):
        return self.path.resolve()

    def relative_to(self, base):
        return self.path.relative_to(base)

    def open(self, mode):
        assert mode == "rb"
        return BytesIO(self.data)


class TerraformResolver(_TerraformResolver):
    def _read(self, module, path, calls):
        # Keep all path, encoding, size and declaration errors with the pinned
        # resolver. Reuse only one file's declarations, never a resolved module.
        read = super()._read
        if not current.get() or self._path(path) is None or path.is_symlink():
            return read(module, path, calls)
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_SOURCE + 1)
            if len(data) > MAX_SOURCE:
                return read(module, path, calls)
            text = data.decode("utf-8-sig")
        except (OSError, UnicodeError):
            return read(module, path, calls)
        snapshot = _Input(path, data)

        def declarations():
            isolated = replace(module, resources={}, variables={}, outputs={}, locals={})
            children: dict[str, AstNode] = {}
            read(isolated, snapshot, children)
            return [
                list(items.values())
                for items in (
                    isolated.resources,
                    isolated.variables,
                    isolated.outputs,
                    isolated.locals,
                    children,
                )
            ]

        name = path.relative_to(self.base).as_posix()
        blocks = cached_sections("tf", name, text, declarations)
        targets = module.resources, module.variables, module.outputs, module.locals, calls
        additions = []
        for target, section in zip(targets, blocks, strict=True):
            for node in section:
                key = ".".join(node.source.path[1:])
                if key in target:
                    return read(module, snapshot, calls)
                additions.append((target, key, node))
        for target, key, node in additions:
            target[key] = node
