"""Localized labels for the interactive view only. Never echo parser input."""

from template_diagram_generator.localization import diagnostic_text
from template_diagram_generator.models import Diagnostic, SourceLocation

from .diagnostic_records import diagnostic_records


def label_diagnostics(graph: dict) -> None:
    graph["diagnostics"] = diagnostic_records(graph)
    labels: dict[str, str] = {}
    for row in graph.get("diagnostics", []):
        row.pop("title", None)
        code = row.get("code")
        if not isinstance(code, str):
            continue
        if code not in labels:
            # The upstream formatter falls back to the original message. Supply
            # an empty one so only translations from the static catalog escape.
            labels[code] = diagnostic_text("ja", Diagnostic(code, "", SourceLocation("")))
        if labels[code]:
            row["title"] = labels[code]
