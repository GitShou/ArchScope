"""Trace simple image launch instructions without invoking Docker or a shell."""

import json
import posixpath
import re
import shlex
from copy import deepcopy
from dataclasses import dataclass, field

from .integration_sources import token


def image_hash(image) -> str | None:
    if (
        not isinstance(image, str)
        or len(image) > 512
        or not re.fullmatch(
            r"(?:[a-z0-9.-]+(?::[0-9]{1,5})?/)?(?:[a-z0-9_][a-z0-9_.-]*/)*"
            r"[a-z0-9_][a-z0-9_.-]*(?::[\w.-]{1,128})?(?:@sha256:[a-f0-9]{64})?",
            image,
        )
    ):
        return None
    return token(image)


def number(value) -> int | None:
    if not isinstance(value, (str, int)):
        return None
    return (
        int(value) if re.fullmatch(r"[0-9]{1,5}", str(value)) and 0 < int(value) <= 65535 else None
    )


def _words(text) -> list[str] | None:
    if isinstance(text, list):
        return text if all(isinstance(i, str) for i in text) else None
    if not isinstance(text, str) or re.search(r"[\r\n;&|<>$\x60]", text):
        return None
    try:
        return shlex.split(text)
    except ValueError:
        return None


def _instructions(text):
    pending = ""
    first = 1
    for line, raw in enumerate(text.splitlines(), 1):
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        if not pending:
            first = line
        if raw.endswith("\\"):
            pending += raw[:-1]
        else:
            yield first, pending + raw
            pending = ""


def startup_images(script: str, line: int) -> dict[str, int]:
    """Only a literal image operand of docker run is deployment evidence."""
    images = {}
    flags = {"--rm", "--init", "--detach", "--interactive", "--tty", "--privileged", "--read-only"}
    parameters = {
        "-e",
        "-p",
        "-v",
        "-w",
        "-u",
        "--env",
        "--env-file",
        "--name",
        "--publish",
        "--volume",
        "--restart",
        "--network",
        "--net",
        "--entrypoint",
        "--user",
        "--platform",
        "--mount",
        "--hostname",
        "--workdir",
        "--log-driver",
        "--label",
    }
    for n, text in _instructions(script):
        if "<<" in text:
            # A following line may be part of a file, not an executed command.
            break
        if not (
            match := re.fullmatch(
                r"(?:sudo\s+)?(?:/usr/(?:local/)?bin/)?docker\s+(?:container\s+)?run\s+(.+)", text
            )
        ):
            continue
        try:
            args = shlex.split(match[1], comments=True)
        except ValueError:
            continue
        i = 0
        while i < len(args):
            arg = args[i]
            if arg in flags or re.fullmatch("-[dit]+", arg):
                i += 1
            elif arg in parameters:
                i += 2
            elif "=" in arg and arg.partition("=")[0] in parameters:
                i += 1
            else:
                if digest := image_hash(arg):
                    images[digest] = (line or 1) + n - 1
                break
    return images


def relative(base: str, path) -> str | None:
    if not isinstance(path, str) or not re.fullmatch(r"[\w./@-]+", path) or path.startswith("/"):
        return None
    value = posixpath.normpath(posixpath.join(base, path))
    return None if value == ".." or value.startswith("../") else value


def _absolute(base, path):
    if not isinstance(path, str) or not re.fullmatch(r"[\w./@-]+", path):
        return None
    if not base and not path.startswith("/"):
        return None
    return posixpath.normpath(posixpath.join(base or "/", path))


@dataclass
class Stage:
    line: int
    cwd: str | None = "/"
    entry: list[str] | None = field(default_factory=list)
    command: list[str] | None = field(default_factory=list)
    shell_entry: bool = False
    expose: set[int] = field(default_factory=set)
    env: dict[str, int | None] = field(default_factory=dict)
    sites: dict[str, int] = field(default_factory=dict)
    copies: list[tuple[str, str | None]] = field(default_factory=list)
    mounts: set[str] = field(default_factory=set)

    def compose_paths(self, config) -> bool:
        """Only resolve paths still supplied by the final image."""
        if config.get("working_dir") is not None:
            cwd = _absolute(None, config["working_dir"])
            if not cwd or not self.copies and cwd != self.cwd:
                return False
            self.cwd = cwd
        volumes = config.get("volumes", [])
        if not isinstance(volumes, list) or config.get("volumes_from"):
            return False
        for volume in volumes:
            if isinstance(volume, dict):
                target = volume.get("target")
            elif isinstance(volume, str):
                # A source may itself have a drive prefix. Use only the container path.
                target = volume.rpartition(":/")[2].split(":", 1)[0]
                if ":/" in volume:
                    target = "/" + target
                elif ":" in volume and not volume.startswith("/"):
                    return False
            else:
                return False
            dest = _absolute(None, target)
            if not dest:
                return False
            self.mounts.add(dest)
        return True

    def source(self, context, path):
        absolute = _absolute(self.cwd, path)
        if not absolute or any(
            absolute == path or absolute.startswith(path.rstrip("/") + "/") for path in self.mounts
        ):
            return None
        for dest, source in reversed(self.copies):
            if absolute == dest or absolute.startswith(dest.rstrip("/") + "/"):
                if source is None:
                    return None
                return relative(source, posixpath.relpath(absolute, dest))
        if self.copies:
            return None
        # Dockerfiles without explicit copies allow only context-local entry points.
        if not self.cwd:
            return None
        local = relative(".", posixpath.relpath(absolute, self.cwd))
        return relative(context, local) if local else None


def _copy(stage, stages, context, raw):
    parts = _words(json.loads(raw)) if raw.startswith("[") else _words(raw)
    parent = None
    while parts and parts[0].startswith("--"):
        opt = parts.pop(0)
        if opt.startswith("--from="):
            parent = opt.partition("=")[2].lower()
    if not parts or len(parts) < 2 or not (dest := _absolute(stage.cwd, parts[-1])):
        return
    for name in parts[:-1]:
        if name in {"package*.json", "package*.json*"}:
            name = "package.json"
        if parent is None:
            source = relative(context, name) if relative(".", name) else None
        elif parent in stages:
            source = stages[parent].source(context, "/" + name.lstrip("/"))
        else:
            source = None
        target = dest
        if posixpath.splitext(name)[1] and (
            parts[-1].endswith("/") or parts[-1] in {".", ".."} or len(parts) > 2
        ):
            target = posixpath.join(dest, posixpath.basename(name))
        stage.copies.append((target, source))


def final_stage(text: str, context: str) -> Stage | None:
    stage = None
    stages: dict[str, Stage] = {}
    for n, text_line in _instructions(text):
        if "<<" in text_line:
            return None
        parts = text_line.split(None, 1)
        cmd, raw = parts[0].upper(), parts[1] if len(parts) > 1 else ""
        if cmd == "FROM":
            match = re.fullmatch(
                r"(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+([\w.-]+))?", raw, re.IGNORECASE
            )
            if not match:
                return None
            parent = stages.get(match[1].lower())
            stage = deepcopy(parent) if parent else Stage(n)
            stage.line = n
            if match[2]:
                stages[match[2].lower()] = stage
        elif stage and cmd in {"CMD", "ENTRYPOINT"}:
            words = _words(json.loads(raw)) if raw.startswith("[") else _words(raw)
            if cmd == "ENTRYPOINT":
                stage.entry = words
                stage.shell_entry = not raw.startswith("[")
                if stage.sites.get("CMD", n) < stage.line:
                    stage.command = []
                    stage.sites.pop("CMD", None)
            else:
                stage.command = words
            stage.sites[cmd] = n
        elif stage and cmd == "WORKDIR":
            stage.cwd = _absolute(stage.cwd, raw)
        elif stage and cmd == "COPY":
            _copy(stage, stages, context, raw)
        elif stage and cmd == "EXPOSE":
            stage.sites[cmd] = n
            for value in raw.split():
                if port := number(value.removesuffix("/tcp")):
                    stage.expose.add(port)
        elif stage and cmd == "ENV":
            stage.sites[cmd] = n
            args = _words(raw) or raw.split()
            if len(args) == 2 and "=" not in args[0]:
                args = ["=".join(args)]
            for arg in args:
                key, _, value = arg.partition("=")
                stage.env[key] = number(value)
    return stage


def _package(files, path, script):
    try:
        content = files[path]
        package = json.loads(content)
        value = package["scripts"][script]
    except (KeyError, ValueError, TypeError, RecursionError):
        return None, 1
    match = re.search(r'"' + re.escape(script) + r'"\s*:', content)
    line = content.count("\n", 0, match.start()) + 1 if match else 1
    return _words(value), line


def launch(files, stage: Stage, context, compose, sites):
    """Resolve direct Node commands and a bounded chain of npm package scripts."""
    entry = stage.entry
    cmd = stage.command
    if compose.get("entrypoint") is not None:
        entry = _words(compose["entrypoint"])
        cmd = []
    elif stage.shell_entry:
        cmd = []
    if compose.get("command") is not None and not (
        stage.shell_entry and compose.get("entrypoint") is None
    ):
        cmd = _words(compose["command"])
    if entry is None or cmd is None:
        return None
    args = entry + cmd
    for _ in range(6):
        if not args:
            return None
        if args[0] == "env":
            args = args[1:]
        while args and re.fullmatch(r"[A-Za-z_]\w*=.*", args[0]):
            key, _, value = args.pop(0).partition("=")
            stage.env[key] = number(value)
        if args[:1] == ["npx"]:
            args = args[1:]
        if not args:
            return None
        executable = posixpath.basename(args[0])
        if executable in {"sh", "bash"} and len(args) == 3 and args[1] == "-c":
            args = _words(args[2]) or []
            continue
        if executable in {"npm", "yarn", "pnpm"}:
            if len(args) < 2:
                return None
            script = args[2] if len(args) > 2 and args[1] in {"run", "run-script"} else args[1]
            if executable == "npm" and args[1] not in {"start", "run", "run-script"}:
                return None
            manifest = stage.source(context, "package.json")
            if not manifest:
                return None
            args, line = _package(files, manifest, script)
            if not args:
                return None
            sites.append({"file": manifest, "line": line})
            continue
        if executable not in {"node", "tsx", "ts-node", "nodejs"}:
            return None
        args = args[1:]
        while args and args[0] in {
            "--enable-source-maps",
            "--no-warnings",
            "--experimental-strip-types",
        }:
            args = args[1:]
        if not args or args[0].startswith("-"):
            return None
        path = stage.source(context, args[0])
        if not path:
            return None
        if posixpath.splitext(path)[1]:
            return path if path in files and path.endswith((".js", ".ts", ".mjs", ".cjs")) else None
        matches = [
            path + ext for ext in (".js", ".ts", ".mjs", ".cjs", "/index.js") if path + ext in files
        ]
        return matches[0] if len(matches) == 1 else None
    return None
