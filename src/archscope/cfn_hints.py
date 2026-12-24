"""Read static name and startup hints locally. Never return script text to a report."""

import re
import shlex
from pathlib import PurePosixPath

_UNKNOWN = "\x00"
_SUB = re.compile(r"\$\{([^{}]+)\}")
_DYNAMIC = re.compile(r"\{\{resolve:(ssm(?:-secure)?|secretsmanager):([^{}\r\n]*)\}\}")
_READ = re.compile(
    r"(?:^|\$\()\s*aws\s+(ssm\s+get-parameters?|secretsmanager\s+get-secret-value)\s+(.+)"
)


def _join(parts, separator=""):
    # A short expression can repeat a long parameter many times.
    size = 0
    result = []
    for part in parts:
        size += len(part) + (len(separator) if result else 0)
        if size > 2**20:
            return _UNKNOWN
        result.append(part)
    return separator.join(result)


class HintText:
    """Render only the text needed for local matching, without reading secret values."""

    def __init__(self, stack, conditions, pseudo):
        self.parameters = stack.parameters
        self.conditions = conditions
        self.pseudo = pseudo

    def _ref(self, name):
        if not isinstance(name, str):
            return _UNKNOWN
        if name in self.pseudo:
            return self.pseudo[name] or _UNKNOWN
        value = self.parameters.get(name)
        if value and value.kind == "literal" and isinstance(value.value, (str, int, float)):
            return str(value.value)
        return _UNKNOWN

    def _one(self, node):
        values = self.strings(node)
        first = next(values, _UNKNOWN)
        return first if next(values, None) is None else _UNKNOWN

    def _sub(self, arg):
        parts = arg.sequence() or ()
        pattern = parts[0].value if len(parts) == 2 else arg.value
        if not isinstance(pattern, str):
            return
        mapping = (parts[1].mapping() or {}) if parts else {}
        resolved = {}
        start = 0
        for match in _SUB.finditer(pattern):
            yield pattern[start : match.start()]
            key = match[1]
            if key.startswith("!"):
                yield "${" + key[1:] + "}"
            elif key in mapping:
                if key not in resolved:
                    resolved[key] = self._one(mapping[key])
                yield resolved[key]
            else:
                yield self._ref(key)
            start = match.end()
        yield pattern[start:]

    def strings(self, node):
        if node is None:
            return
        if isinstance(node.value, str):
            yield node.value
            return
        fields = node.mapping() or {}
        if len(fields) == 1:
            key, arg = next(iter(fields.items()))
            if key == "Fn::If":
                parts = arg.sequence() or ()
                if len(parts) == 3 and isinstance(parts[0].value, str):
                    test = self.conditions.get(parts[0].value)
                    # Unknown alternatives are separate conditional hints, never concatenated.
                    if test is not False:
                        yield from self.strings(parts[1])
                    if test is not True:
                        yield from self.strings(parts[2])
                return
            if key == "Fn::Sub":
                yield _join(self._sub(arg))
                return
            if key == "Fn::Join":
                parts = arg.sequence() or ()
                if len(parts) == 2 and isinstance(parts[0].value, str):
                    values = parts[1].sequence()
                    if values is not None:
                        yield _join((self._one(item) for item in values), parts[0].value)
                return
            if key == "Ref":
                yield self._ref(arg.value)
                return
            if key.startswith("Fn::") and key != "Fn::Base64":
                return
        for child in fields.values():
            yield from self.strings(child)
        for child in node.sequence() or ():
            yield from self.strings(child)


def _init_sets(text, resource):
    for line in text.replace("\\\n", " ").splitlines():
        match = re.match(r"^\s*(?:sudo\s+)?(?:/[\w./-]+/)?cfn-init\s+(.+)", line)
        if not match:
            continue
        try:
            args = shlex.split(match[1], comments=True)
        except ValueError:
            continue
        selected = None
        sets = None
        for i, arg in enumerate(args):
            key, sep, value = arg.partition("=")
            if not sep:
                value = args[i + 1] if i + 1 < len(args) else ""
            if key in {"-r", "--resource"}:
                selected = value
            if key in {"-c", "--configsets"}:
                sets = value
        if selected == resource:
            yield sets


def _selected_configs(sets, groups):
    if sets is None:
        yield "config"
        return
    pending = [(True, name) for name in reversed(sets.split(","))]
    seen = set()
    while pending:
        group, name = pending.pop()
        if not isinstance(name, str) or (group, name) in seen:
            continue
        seen.add((group, name))
        if not group:
            yield name
        elif name in groups:
            for entry in reversed(groups[name].sequence() or ()):
                nested = (entry.mapping() or {}).get("ConfigSet")
                pending.append((nested is not None, nested.value if nested else entry.value))


def init_commands(init, script, resource, strings):
    """Follow selected cfn-init commands and directly invoked generated files."""
    if not init:
        return
    configs = init.mapping() or {}
    groups = (configs["configSets"].mapping() or {}) if "configSets" in configs else {}
    files = {}
    for sets in _init_sets(script, resource):
        for name in _selected_configs(sets, groups):
            if name not in configs:
                continue
            config = configs[name].mapping() or {}
            if "files" in config:
                for path, item in (config["files"].mapping() or {}).items():
                    files[path] = (item.mapping() or {}).get("content")
            if "commands" not in config:
                continue
            for item in (config["commands"].mapping() or {}).values():
                fields = item.mapping() or {}
                command = fields.get("command")
                if not command or command.sequence():
                    continue
                cwd = next(strings(fields.get("cwd")), "")
                for text in strings(command):
                    yield text, command.source.line
                    for line in text.splitlines():
                        call = re.match(r"^\s*(?:(?:ba)?sh\s+)?((?:/|\./)[\w./-]+)(?:\s|$)", line)
                        if call and (content := files.get(str(PurePosixPath(cwd) / call[1]))):
                            for body in strings(content):
                                yield body, content.source.line


def dynamic_names(text):
    """Drop version, JSON key and secret selectors. Do not guess an ARN's resource name."""
    for match in _DYNAMIC.finditer(text):
        service, expression = match.groups()
        name, _, selector = expression.partition(":")
        secret = service == "secretsmanager"
        if (
            not re.fullmatch(r"[A-Za-z0-9/_+=.@-]+", name)
            or name == "arn"
            or (not secret and selector and not selector.isdecimal())
        ):
            name = None
        yield "SecretsManager" if secret else "SSM", name


def startup_reads(text, region=None):
    """Recognize name arguments, not shell semantics. An opaque name cannot prove a link."""
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = _READ.search(line)
        if not match:
            continue
        service = "SSM" if match[1].startswith("ssm") else "SecretsManager"
        flag = (
            "--secret-id"
            if service == "SecretsManager"
            else ("--names" if match[1].endswith("parameters") else "--name")
        )
        try:
            args = shlex.split(match[2].removesuffix(")"), comments=True)
        except ValueError:
            continue
        external = False
        for i, value in enumerate(args):
            option, eq, target = value.partition("=")
            if option in {"--profile", "--endpoint-url"}:
                external = True
            elif option == "--region":
                if not eq:
                    target = args[i + 1] if i + 1 < len(args) else ""
                if target != region:
                    external = True
        if external:
            yield service, None
            continue
        for i, token in enumerate(args):
            option, eq, value = token.partition("=")
            if option != flag:
                continue
            names = [value] if eq else args[i + 1 :]
            for name in names:
                if name.startswith("--"):
                    break
                yield service, name if re.fullmatch(r"[A-Za-z0-9/_+=.@-]+", name) else None
                if flag != "--names":
                    break
            break
