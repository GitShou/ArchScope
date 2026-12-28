"""Existing storage keys. Preserve their exact encoding until data migration."""

import hashlib
import json
from pathlib import Path

REGISTERED_PREFIX = "registered:"


def workspace_key(resolved_base: Path | str, env: str, *, allow_external: bool) -> str:
    """Project catalog and Git snapshots share the same workspace boundary."""
    prefix = "picker:" if allow_external else ""
    return hashlib.sha256((prefix + env + str(resolved_base)).encode()).hexdigest()


def registered_budget(workspace: str, name: str) -> str:
    """Monthly spend survives deletion and registration under the same name."""
    return f"{REGISTERED_PREFIX}{workspace}:{name}"


def registered(workspace: str, name: str, generation: str | None) -> str:
    """History, annotations, reviews, layouts and preferences belong to one generation."""
    base = registered_budget(workspace, name)
    return base if generation is None else f"{base}:{generation}"


def direct(
    repo: Path, config: Path | None, snapshot: Path | None, mapping: Path | None, env: str
) -> str:
    """Direct launches use one key for history and billing. Missing paths encode as 'None'."""
    paths = json.dumps([str(repo), str(config), str(snapshot), str(mapping)])
    key = hashlib.sha256(paths.encode()).hexdigest()
    return "personal:" + key if env == "personal" else key


def view_key(scope: str) -> str:
    return hashlib.sha256(scope.encode()).hexdigest()


def project_uid(scope: str) -> str:
    """One immutable ID per registration generation, including pre-unification projects."""
    return hashlib.sha256(("project:" + scope).encode()).hexdigest()
