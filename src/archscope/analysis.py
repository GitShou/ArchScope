"""Shared offline analysis for the CLI, web jobs and benchmark harness."""

import re
from pathlib import Path

import yaml

from .adapters import ANALYSIS_ERRORS, parse
from .data_paths import overlaps_package
from .discover import discover, file_skipped, root_id
from .input_files import iac_candidate


def analyze_project(
    base: Path, config: Path | None, *, preview: bool = False, cfn_inputs=None, source_map=None
) -> dict:
    if overlaps_package(base):
        raise ValueError("Select a repository separate from the portable application")
    settings = yaml.safe_load(config.read_text(encoding="utf-8-sig")) if config else {}
    if cfn_inputs and isinstance(settings, dict):
        settings["cfn_inputs"] = cfn_inputs
    if isinstance(settings, dict) and "repositories" in settings:
        from .workspace import workspace

        return workspace(base, settings, analyze_single, preview, source_map=source_map)
    if config and isinstance(settings, dict) and "roots" not in settings:
        raise ValueError("roots")
    from .endpoints import correlate

    result = analyze_single(base, settings, preview=preview)
    correlate(result)
    return result


def analyze_single(base, settings, *, preview=False):
    from .jobs import analyse_cached

    return analyse_cached(
        base, settings, preview, lambda: _analyze_single(base, settings, preview=preview)
    )


def _iac_coverage(repository, settings, roots, analyzed, issues):
    # Excluded files cannot be assumed to contain roots. Count them separately
    # from discovered root templates/directories and their parse outcomes.
    analyzed = analyzed.intersection(key for key, _, _ in roots)
    by_kind = {}
    for kind in ("cfn", "terraform"):
        ids = {key for key, source, _ in roots if source == kind}
        by_kind[kind] = {
            "roots": len(ids),
            "analyzed": len(ids & analyzed),
            "skipped": len(ids - analyzed),
        }
    return {
        "repository": repository,
        "mode": "explicit" if "roots" in settings else "auto",
        "roots": len(roots),
        "analyzed": len(analyzed),
        "skipped": len(roots) - len(analyzed),
        "excluded_files": sum(issue["code"] == "IAC_FILE_SKIPPED" for issue in issues),
        "by_kind": by_kind,
    }


def _snapshot_issues(inventory, *, tf_modules: set[Path] | None = None) -> list[dict]:
    issues = []
    for rel, reason in inventory.omitted_files.items():
        path = Path(rel)
        # Follow the platform's case rules, as in tf_dependencies.var_shapes.
        tf_vars = any(
            path.match(pattern)
            for pattern in (
                "terraform.tfvars",
                "terraform.tfvars.json",
                "*.auto.tfvars",
                "*.auto.tfvars.json",
            )
        )
        if tf_modules is None:
            relevant = iac_candidate(path) or tf_vars
        else:
            relevant = path.parent in tf_modules and (path.suffix.lower() == ".tf" or tf_vars)
        if relevant:
            issues.append(file_skipped(rel, reason))
    if inventory.omissions_incomplete:
        issues.append({"severity": "warning", "code": "IAC_OMISSIONS_INCOMPLETE"})
    return issues


def _analyze_single(base, settings, *, preview=False):
    if not isinstance(settings, dict) or set(settings) - {
        "project",
        "environment",
        "roots",
        "repository",
        "cfn_inputs",
    }:
        raise ValueError("configuration")

    def identifier(value):
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,60}", value):
            raise ValueError("identifier")
        return value

    scope = [
        identifier(settings.get(k, default))
        for k, default in (("project", "local"), ("repository", "main"), ("environment", "dev"))
    ]
    roots = []
    inputs = {}
    seen = set()
    paths = set()
    # The fingerprint already covers all discovery candidates. Resolve automatic
    # roots only on a cache miss; an explicit empty roots list stays explicit.
    if "roots" in settings and not isinstance(settings["roots"], list):
        raise ValueError("roots")
    if "roots" in settings:
        items = settings["roots"]
        discovery_issues = []
    else:
        found = discover(base, scope=scope, cfn_inputs=settings.get("cfn_inputs"))
        items = found["roots"]
        discovery_issues = found["diagnostics"]
    from .app_inventory import Inventory
    from .pipeline import extract

    inventory = Inventory(scope[1])
    ci, edges, warnings = extract(base, scope, application=True, inventory=inventory)
    unit = inventory.finish(warnings)
    if "roots" not in settings:
        discovery_issues.extend(_snapshot_issues(inventory))
    for issue in discovery_issues:
        issue["repository"] = scope[1]
    has_app = (
        any(unit["server"].get(k) for k in ("routes", "operations", "specs"))
        or any(unit["client"].get(k) for k in ("pages", "calls"))
        or unit["deploy"].get("proxies")
        or unit["deploy"].get("errors")
        or unit["deploy"].get("issues")
        or unit["report"]["languages"]
    )
    if not items and not ci and not has_app:
        from .workspace import NoAnalysisTargets

        raise NoAnalysisTargets(
            "no analysis targets",
            unit["report"],
            discovery_issues,
            _iac_coverage(scope[1], settings, [], set(), discovery_issues),
        )
    for item in items:
        if not isinstance(item, dict) or set(item) - {"region", "parameters", "stack_name"} != {
            "id",
            "kind",
            "path",
        }:
            raise ValueError("root fields")
        key = identifier(item["id"])
        kind = item["kind"]
        if not isinstance(item["path"], str) or Path(item["path"]).drive:
            raise ValueError("path")
        path = (base / item["path"]).resolve()
        if not path.is_relative_to(base) or key in seen or path in paths:
            raise ValueError("duplicate or external input")
        if not ((kind == "cfn" and path.is_file()) or (kind == "terraform" and path.is_dir())):
            raise ValueError("root type")
        seen.add(key)
        paths.add(path)
        roots.append((root_id(scope, key), kind, path))
        if kind == "cfn":
            uid = roots[-1][0]
            overrides = settings.get("cfn_inputs", {})
            custom = overrides.get(uid, {})
            inputs.update((k, v) for k, v in overrides.items() if k.startswith(uid + "/"))
            if not isinstance(item.get("parameters", {}), dict) or not isinstance(
                item.get("region", ""), str
            ):
                raise ValueError("root configuration")
            inputs[uid] = {
                "stack_name": custom.get("stack_name") or item.get("stack_name"),
                "account_id": custom.get("account_id"),
                "region": custom.get("region", item.get("region")),
                "parameters": {**item.get("parameters", {}), **custom.get("parameters", {})},
            }
    roots.sort()
    try:
        result = (
            parse(base, roots, preview=preview, cfn_inputs=inputs)
            if roots
            else {
                "nodes": {},
                "edges": [],
                "references": {},
                "containers": {},
                "evidence": {},
                "memberships": [],
                "stack_references": [],
                "code_operations": [],
                "diagnostics": [],
                "metadata": {
                    "templates": [],
                    "roots": [],
                    "stack_status": {},
                    "input_formats": {},
                    "partial": False,
                },
                **({"candidates": []} if preview else {}),
            }
        )
    except ANALYSIS_ERRORS as failure:
        # Keep cross-stack resolution intact by retrying all healthy roots together.
        valid = []
        problems = []
        for root in roots:
            try:
                parse(base, [root], cfn_inputs=inputs)
            except ANALYSIS_ERRORS as error:
                problems.append(
                    {
                        "severity": "warning",
                        "code": "ROOT_SKIPPED",
                        "scope": root[0],
                        "repository": scope[1],
                        "file": root[2].relative_to(base).as_posix(),
                        "reason": type(error).__name__,
                    }
                )
            else:
                valid.append(root)
        if not valid or not problems:
            # Preserve the resolver exception for single-repository callers.
            # A larger workspace can still report this repository's omissions.
            failure.iac_diagnostics = discovery_issues + problems
            failure.iac_coverage = _iac_coverage(scope[1], settings, roots, set(), discovery_issues)
            raise
        result = parse(base, valid, preview=preview, cfn_inputs=inputs)
        result["diagnostics"].extend(problems)
        result["metadata"]["partial"] = True
    if "roots" in settings and any(kind == "terraform" for _, kind, _ in roots):
        # A selected module may import a sibling directory. The resolver's
        # template list includes the actual directories, not just root inputs.
        # Match Git paths as extracted: Windows folds directory case, Linux does not.
        modules = {Path(name) for name in result["metadata"]["templates"]}
        for issue in _snapshot_issues(inventory, tf_modules=modules):
            discovery_issues.append({**issue, "repository": scope[1]})
    warnings.extend(discovery_issues)
    result["_applications"] = [unit]
    if "roots" not in settings and found["non_templates"]:
        result["metadata"]["non_templates"] = {scope[1]: found["non_templates"]}
    result["metadata"]["iac_coverage"] = [
        _iac_coverage(scope[1], settings, roots, set(result["metadata"]["roots"]), discovery_issues)
    ]
    result["nodes"].update(ci)
    result["edges"].extend(edges)
    result["diagnostics"].extend(warnings)
    if warnings or any(d.get("code") == "INVALID_RESOURCE" for d in result["diagnostics"]):
        result["metadata"]["partial"] = True
    result["metadata"]["scope"] = dict(
        zip(("project", "repository", "environment"), scope, strict=True)
    )
    return result
