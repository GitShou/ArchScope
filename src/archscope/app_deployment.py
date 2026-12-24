"""Join final Docker launch instructions, Compose ports and Express listener evidence."""

import posixpath
import re
from collections import defaultdict
from copy import deepcopy

import yaml

from .app_containers import final_stage, image_hash, launch, number, relative, startup_images
from .app_nginx import forward, nginx
from .integration_sources import docker_builds

__all__ = ["analyze", "forward", "startup_images"]


class _Map(dict):
    """Retain line numbers without exporting any raw configuration."""

    def __init__(self, loader, node):
        super().__init__()
        self.lines = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node)
            if not isinstance(key, str) or key in self:
                raise ValueError
            self[key] = loader.construct_object(value_node)
            self.lines[key] = key_node.start_mark.line + 1


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, lambda loader, node: _Map(loader, node)
)


def _services(files, errors):
    for rel, text in files.items():
        if not re.fullmatch(
            r"(?:docker-)?compose(?:[.-][\w.-]+)?\.ya?ml", posixpath.basename(rel), re.IGNORECASE
        ):
            continue
        try:
            document = yaml.load(text, Loader=_Loader)
            services = document.get("services", {}) if isinstance(document, dict) else {}
            if not isinstance(services, _Map):
                if services == {}:
                    continue
                raise TypeError
            for service, config in services.items():
                if not re.fullmatch(
                    r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", service
                ) or not isinstance(config, _Map):
                    raise ValueError
                yield rel, services.lines[service], service, config
        except (ValueError, TypeError, yaml.YAMLError, RecursionError):
            errors.append(rel)


def _ports(config):
    ports = config.get("ports", [])
    if not isinstance(ports, list):
        return []
    result = []
    for row in ports:
        if isinstance(row, dict):
            if row.get("protocol", "tcp") != "tcp":
                continue
            target = number(row.get("target"))
            published = number(row.get("published"))
        elif isinstance(row, (str, int)):
            item = str(row).removesuffix("/tcp")
            parts = item.split(":")
            target = number(parts[-1])
            published = number(parts[-2]) if len(parts) >= 2 else None
        else:
            continue
        if target:
            result.append((target, published))
    return list(dict.fromkeys(result))


def _build(config, base):
    if "build" not in config:
        return None, None
    build = config["build"]
    if isinstance(build, str):
        build = {"context": build}
    if not isinstance(build, dict) or any(k in build for k in ("target", "dockerfile_inline")):
        return None, None
    root = relative(base, build.get("context", "."))
    return (root, relative(root, build.get("dockerfile", "Dockerfile"))) if root else (None, None)


def _env(stage, config):
    if "env_file" in config:
        # Never read .env files. Explicit environment and command values take precedence.
        stage.env.clear()
    data = config.get("environment")
    if isinstance(data, dict):
        stage.env.update((k, number(v)) for k, v in data.items())
    elif isinstance(data, list):
        for pair in data:
            if not isinstance(pair, str):
                continue
            k, _, v = pair.partition("=")
            stage.env[k] = number(v)


def _row(docker, config, service, digest, sites, context, files, entries, stages, errors) -> dict:
    result: dict = {
        "file": docker or sites[0]["file"],
        "line": 1,
        "entry": None,
        "app_files": [],
        "port": None,
        "target": None,
        "published": None,
        "service": service,
        "image_hash": digest,
        "sites": sites,
    }
    stage = None
    if docker and docker in files:
        try:
            if (docker, context) not in stages:
                stages[docker, context] = final_stage(files[docker], context)
            stage = deepcopy(stages[docker, context])
        except (ValueError, TypeError, RecursionError):
            errors.append(docker)
    if not stage:
        if sites:
            result.update(file=sites[0]["file"], line=sites[0]["line"])
        result["reason"] = "最終ステージの Dockerfile を特定できない"
    else:
        result["line"] = stage.line
        if config.get("entrypoint") is not None:
            stage.sites.pop("ENTRYPOINT", None)
            stage.sites.pop("CMD", None)
        if config.get("command") is not None:
            stage.sites.pop("CMD", None)
        sites.extend({"file": docker, "line": line} for line in [stage.line, *stage.sites.values()])
        _env(stage, config)
        entry = (
            launch(files, stage, context, config, sites) if stage.compose_paths(config) else None
        )
        result["entry"] = entry
        listeners = entries.get(entry, [])
        if not entry:
            result["reason"] = "起動コマンドからソースを特定できない"
        elif len(listeners) != 1:
            sites.append({"file": entry, "line": 1})
            result["reason"] = "起動ファイルの待受箇所が一意に決まらない"
        else:
            listener = listeners[0]
            result["app_files"] = list(dict.fromkeys([entry, listener.get("app") or entry]))
            sites.append({"file": entry, "line": listener["line"]})
            env = listener.get("env")
            port = stage.env.get(env, listener.get("port"))
            if env and env not in stage.env and "env_file" in config:
                port = None
            result["port"] = number(port)
            if not result["port"]:
                result["reason"] = "待受ポートが動的または不明"
    ports = _ports(config)
    matches = [p for p in ports if p[0] == result["port"]]
    if len(matches) == 1:
        result["target"], result["published"] = matches[0]
    elif len(ports) == 1:
        result["target"], result["published"] = ports[0]
        if result["port"]:
            result["reason"] = "待受ポートとコンテナ側ポートが異なる"
    elif len(ports) > 1:
        result.setdefault("reason", "公開ポートの対応が一意に決まらない")
    elif stage and len(stage.expose) == 1:
        result["target"] = next(iter(stage.expose))
    result["sites"] = [
        {"file": f, "line": n} for f, n in dict.fromkeys((s["file"], s["line"]) for s in sites)
    ]
    return result


def analyze(files: dict[str, str], listeners=None) -> dict:
    """One repository, with POSIX-relative paths. Return selectors and source sites only."""
    errors: list[str] = []
    proxies = nginx(files, errors)
    builds: dict = defaultdict(dict)
    names = []
    for path, text in files.items():
        name = posixpath.basename(path)
        if name == "Dockerfile" or name.startswith("Dockerfile."):
            names.append(path)
        elif path.endswith((".sh", ".ps1")) and "docker" in text:
            for docker, build in docker_builds(path, text):
                if docker in files:
                    builds[docker][build["image"]] = {"file": path, "line": build["line"]}
    if listeners is None and names:
        from .server_analysis import analyze as express

        listeners = express(files).get("listeners")
    entries: dict = defaultdict(list)
    for listener in listeners or ():
        entries[listener["file"]].append(listener)
    rows = []
    stages: dict = {}
    used = set()
    for file, line, service, config in _services(files, errors):
        context, docker = _build(config, posixpath.dirname(file))
        digest = image_hash(config.get("image"))
        sites = [{"file": file, "line": line}]
        sites.extend(
            {"file": file, "line": config.lines[k]}
            for k in (
                "build",
                "image",
                "ports",
                "command",
                "entrypoint",
                "environment",
                "working_dir",
                "volumes",
                "volumes_from",
                "env_file",
            )
            if k in config
        )
        if digest and "build" not in config:
            candidates = [k for k, b in builds.items() if digest in b]
            if len(candidates) == 1:
                docker = candidates[0]
                context = posixpath.dirname(docker) or "."
                sites.append(builds[docker][digest])
        elif docker and "image" not in config and len(builds[docker]) == 1:
            digest, build_site = next(iter(builds[docker].items()))
            sites.append(build_site)
        if docker:
            used.add(docker)
        rows.append(
            _row(docker, config, service, digest, sites, context, files, entries, stages, errors)
        )
    for docker in names:
        if docker in used:
            continue
        images = builds[docker]
        digest = next(iter(images)) if len(images) == 1 else None
        sites = [images[digest]] if digest else []
        row = _row(
            docker,
            {},
            None,
            digest,
            sites,
            posixpath.dirname(docker) or ".",
            files,
            entries,
            stages,
            errors,
        )
        if len(images) > 1:
            row.setdefault("reason", "ビルド対象のイメージ名が一意に決まらない")
        rows.append(row)
    return {"containers": rows, "proxies": proxies, "errors": sorted(set(errors))}
