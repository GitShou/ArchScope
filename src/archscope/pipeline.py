"""Extract job ordering and image stage dependencies without evaluating commands."""

import hashlib
import re

import yaml

from . import endpoints
from .integration_sources import application_signals, docker_builds
from .operations import scan


def extract(
    base, scope, *, php_files=None, application=False, inventory=None
) -> tuple[dict, list, list]:
    services: list = []
    workloads: list = []
    nodes: dict = {}
    edges: dict[tuple[str, str, str], dict] = {}
    diagnostics: list = []
    images: dict[str, list] = {}
    stages_by_file = {}

    def vertex(kind, name, line=None, *, identity=None):
        key = (scope, rel, kind, identity if identity is not None else name)
        ident = "ci-" + hashlib.sha256(repr(key).encode()).hexdigest()[:24]
        nodes[ident] = {
            "id": ident,
            "logical_id": name,
            "type": "CI::" + kind,
            "state": "true",
            "source": {"template": rel, "line": line},
        }
        return ident

    def connect(a, b, kind, line=None):
        if a == b:
            return
        key = (a, b, kind)
        if key not in edges:
            # Only Docker currently has multiple kinds between the same pair of nodes.
            # Keep the existing IDs for other pipelines and endpoint relationships.
            suffix = (
                hashlib.sha256(repr(key).encode()).hexdigest()[:24]
                if kind in {"FROM", "COPY"}
                else a + b
            )
            edges[key] = {
                "id": "edge-" + suffix,
                "source_id": a,
                "target_id": b,
                "kind": kind,
                "status": "conditional"
                if kind in {"SELECTOR", "HTTP", "DB", "SQL"}
                else "confirmed",
                "origin": "automatic",
                "rule_id": "ci." + kind,
                "operation": None,
                "evidence_ids": [],
            }
        if line is not None:
            edges[key].setdefault("source_lines", []).append(line)

    if php_files is not None:
        from pathlib import Path

        for rel, raw in php_files:
            try:
                endpoints.scan(Path(rel), raw.decode("utf-8-sig"), vertex, connect, nodes)
            except (ValueError, RecursionError):
                diagnostics.append({"severity": "warning", "code": "PHP_INCOMPLETE", "scope": rel})
        return nodes, list(edges.values()), diagnostics

    for folder, dirs, files in base.walk():
        dirs[:] = sorted(
            d
            for d in dirs
            if d
            not in {
                ".git",
                ".codex",
                ".next",
                ".yarn",
                "coverage",
                ".aws",
                ".venv",
                "node_modules",
                ".terraform",
                "build",
                "dist",
                "diagram-output",
                "__pycache__",
            }
            and not (folder / d).is_symlink()
            and not (folder / d).is_junction()
        )
        for name in sorted(files):
            path = folder / name
            workflow = folder == base / ".github" / "workflows" and path.suffix in (".yaml", ".yml")
            rel = path.relative_to(base).as_posix()
            if inventory is not None and not inventory.include(path, rel):
                continue
            if (
                inventory is None
                and name != "Dockerfile"
                and path.suffix.lower()
                not in (
                    ".yaml",
                    ".yml",
                    ".sh",
                    ".ps1",
                    ".js",
                    ".ts",
                    ".py",
                    ".php",
                    ".json",
                    ".sql",
                )
            ):
                continue
            if path.is_symlink() or not path.is_file():
                continue
            try:
                if path.stat().st_size > (2097152 if path.suffix.lower() == ".php" else 524288):
                    if inventory is not None:
                        inventory.exclude(rel, "ファイル容量の上限")
                    if not workflow and name != "Dockerfile":
                        continue
                    raise ValueError
                text = path.read_text(encoding="utf-8-sig")
                if inventory is not None:
                    inventory.capture(path, rel, text)
                if path.suffix.lower() in {".sh", ".ps1"} and "docker" in text:
                    for target, build in docker_builds(rel, text):
                        images.setdefault(target, []).append(build)
                if name == "Dockerfile":
                    stages: dict = {}
                    stage_index = 0
                    current = None
                    for line, source in enumerate(text.splitlines(), 1):
                        match = re.fullmatch(
                            r"\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+([\w.-]+))?\s*",
                            source,
                            re.IGNORECASE,
                        )
                        if match:
                            parent = stages.get(match[1].lower())
                            label = match[2] or f"stage-{line}"
                            current = vertex(
                                "Docker::Stage",
                                label,
                                line,
                                identity=match[2] or stage_index,
                            )
                            stage_index += 1
                            stages[label.lower()] = current
                            if parent:
                                connect(parent, current, "FROM", line)
                        elif current and (
                            match := re.match(
                                r"\s*COPY\s+--from=([\w.-]+)\s+", source, re.IGNORECASE
                            )
                        ):
                            parent = stages.get(match[1].lower())
                            if parent:
                                connect(parent, current, "COPY", line)
                    if current:
                        stages_by_file[rel] = current
                    continue
                if not workflow and path.suffix.lower() in {
                    ".js",
                    ".ts",
                    ".py",
                    ".php",
                    ".json",
                    ".sql",
                    ".yml",
                    ".yaml",
                }:
                    try:
                        endpoints.scan(path, text, vertex, connect, nodes)
                        if application and (facts := application_signals(rel, text)):
                            key = vertex("Code::Source", path.name, facts.get("line"))
                            if "framework" in facts:
                                nodes[key]["framework"] = facts.pop("framework")
                            nodes[key]["_app_hints"] = facts
                    except (SyntaxError, ValueError, yaml.YAMLError, RecursionError):
                        diagnostics.append(
                            {"severity": "warning", "code": "ENDPOINT_INCOMPLETE", "scope": rel}
                        )
                    if path.suffix.lower() not in {".yml", ".yaml"}:
                        continue
                if not workflow:
                    scan(path, text, vertex, connect, services, workloads)
                    continue
                data = yaml.load(text, Loader=yaml.BaseLoader)
                jobs = data.get("jobs") if isinstance(data, dict) else None
                if not isinstance(jobs, dict) or len(jobs) > 500:
                    raise ValueError
                ids = {
                    key: vertex("GitHub::Job", key)
                    for key, body in jobs.items()
                    if isinstance(body, dict)
                    and isinstance(key, str)
                    and re.fullmatch(r"[a-zA-Z_][\w-]{0,99}", key)
                }
                for key, ident in ids.items():
                    deps = jobs[key].get("needs", [])
                    if isinstance(deps, str):
                        deps = [deps]
                    if not isinstance(deps, list) or len(deps) > 500:
                        raise ValueError
                    for dep in sorted({d for d in deps if isinstance(d, str) and d in ids}):
                        connect(ids[dep], ident, "NEEDS")
            except InterruptedError:
                raise
            except (ValueError, TypeError, RecursionError, yaml.YAMLError, OSError):
                diagnostics.append(
                    {"severity": "warning", "code": "PIPELINE_INCOMPLETE", "scope": rel}
                )
    for file, stage in stages_by_file.items():
        if file in images:
            nodes[stage]["_app_hints"] = {"builds": images[file]}
    for sid, ns, selector in services:
        for wid, namespace, labels in workloads:
            if ns == namespace and selector <= labels:
                connect(sid, wid, "SELECTOR")
    return nodes, list(edges.values()), diagnostics
