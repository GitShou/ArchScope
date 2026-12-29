"""Extract job ordering and image stage dependencies without evaluating commands."""

import hashlib
import re
from collections.abc import Iterator
from functools import partial
from pathlib import Path

import yaml

from . import endpoints
from .input_files import EXCLUDED_DIRS
from .integration_sources import application_signals, docker_builds
from .operations import scan


def _workflow(text: str, vertex, connect) -> None:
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


def _docker_stages(text: str, vertex, connect) -> str | None:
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
            match := re.match(r"\s*COPY\s+--from=([\w.-]+)\s+", source, re.IGNORECASE)
        ):
            parent = stages.get(match[1].lower())
            if parent:
                connect(parent, current, "COPY", line)
    return current


def _pipeline_files(base: Path, inventory) -> Iterator[tuple[Path, str, bool]]:
    for folder, dirs, files in base.walk():
        dirs[:] = sorted(
            d
            for d in dirs
            if d.lower() not in EXCLUDED_DIRS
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
                and not name.startswith("Dockerfile.")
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
            yield path, rel, workflow


def _scan_application(path, rel, text, application, vertex, connect, nodes, diagnostics):
    try:
        endpoints.scan(path, text, vertex, connect, nodes)
        if application and (facts := application_signals(rel, text)):
            key = vertex("Code::Source", path.name, facts.get("line"))
            if "framework" in facts:
                nodes[key]["framework"] = facts.pop("framework")
            nodes[key]["_app_hints"] = facts
    except (SyntaxError, ValueError, yaml.YAMLError, RecursionError):
        diagnostics.append({"severity": "warning", "code": "ENDPOINT_INCOMPLETE", "scope": rel})


def _connect(edges, a, b, kind, line=None):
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
            if kind in {"SELECTOR", "HTTP", "DB", "SQL", "COMPOSE_BUILD", "COMPOSE_DEPENDS_ON"}
            else "confirmed",
            "origin": "automatic",
            "rule_id": "ci." + kind,
            "operation": None,
            "evidence_ids": [],
        }
    if line is not None:
        edges[key].setdefault("source_lines", []).append(line)


def _service_links(services, workloads, connect):
    for sid, ns, selector in services:
        for wid, namespace, labels in workloads:
            if ns == namespace and selector <= labels:
                connect(sid, wid, "SELECTOR")


def _read_source(path: Path, rel: str, workflow: bool, inventory) -> str | None:
    if path.stat().st_size > (2097152 if path.suffix.lower() == ".php" else 524288):
        if inventory is not None:
            inventory.exclude(rel, "ファイル容量の上限")
        if not workflow and path.name != "Dockerfile":
            return None
        raise ValueError
    text = path.read_text(encoding="utf-8-sig")
    if inventory is not None:
        inventory.capture(path, rel, text)
    return text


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

    connect = partial(_connect, edges)

    if php_files is not None:
        for rel, raw in php_files:
            try:
                endpoints.scan(Path(rel), raw.decode("utf-8-sig"), vertex, connect, nodes)
            except (ValueError, RecursionError):
                diagnostics.append({"severity": "warning", "code": "PHP_INCOMPLETE", "scope": rel})
        return nodes, list(edges.values()), diagnostics

    for path, rel, workflow in _pipeline_files(base, inventory):
        name = path.name
        try:
            text = _read_source(path, rel, workflow, inventory)
            if text is None:
                continue
            if path.suffix.lower() in {".sh", ".ps1"} and "docker" in text:
                for target, build in docker_builds(rel, text):
                    images.setdefault(target, []).append(build)
            if name == "Dockerfile" or name.startswith("Dockerfile."):
                current = _docker_stages(text, vertex, connect)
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
                _scan_application(path, rel, text, application, vertex, connect, nodes, diagnostics)
                if path.suffix.lower() not in {".yml", ".yaml"}:
                    continue
            if not workflow:
                scan(path, text, vertex, connect, services, workloads)
                continue
            _workflow(text, vertex, connect)
        except InterruptedError:
            raise
        except (ValueError, TypeError, RecursionError, yaml.YAMLError, OSError):
            diagnostics.append({"severity": "warning", "code": "PIPELINE_INCOMPLETE", "scope": rel})
    for file, stage in stages_by_file.items():
        if file in images:
            nodes[stage]["_app_hints"] = {"builds": images[file]}
    if inventory is not None:
        inventory.omissions(base)
        for rel in inventory.compose.documents:
            inventory.compose.graph(rel, stages_by_file, vertex, connect)
    _service_links(services, workloads, connect)
    return nodes, list(edges.values()), diagnostics
