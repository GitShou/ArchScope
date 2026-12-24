"""Static nginx locations. Do not resolve DNS, execute regexes or expand variables."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .client_analysis import sanitize_path


@dataclass
class _Directive:
    args: list[str]
    line: int
    children: list["_Directive"] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.args[0]


_LEX = re.compile(
    r"""[ \r\n\t]+|#[^\n]*|[{};]|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|(?:\$\{[^{}\n]*\}|[^{};"'#\s$]|\$(?!\{))+"""
)
_HOST = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,252}")


def _parse(text: str) -> list[_Directive]:
    root: list[_Directive] = []
    blocks = [root]
    args: list[str] = []
    line = start = 1
    pos = 0
    for item in _LEX.finditer(text):
        if pos != item.start() or len(blocks) > 48 or len(args) > 512:
            raise ValueError
        pos = item.end()
        word = item[0]
        if word.isspace() or word.startswith("#"):
            line += word.count("\n")
            continue
        if word == "}":
            if len(blocks) == 1 or args:
                raise ValueError
            blocks.pop()
        elif word in {"{", ";"}:
            if not args:
                raise ValueError
            directive = _Directive(args, start)
            blocks[-1].append(directive)
            if word == "{":
                blocks.append(directive.children)
            args = []
        else:
            if not args:
                start = line
            args.append(word[1:-1] if word[0] in "'\"" else word)
        line += word.count("\n")
    if args or pos != len(text) or len(blocks) != 1:
        raise ValueError
    return root


def _path(value: str) -> bool:
    # Keep trailing slashes intact for nginx's literal URI substitution.
    return bool(sanitize_path(value))


def _endpoint(address: str, default: int) -> tuple[str, int] | None:
    host, sep, port = address.partition(":")
    if not _HOST.fullmatch(host) or re.search(r"(?:ASIA|AKIA)[A-Z0-9]{16}", host):
        return None
    if sep and (not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535):
        return None
    return host.lower(), int(port) if sep else default


def _pass(value: str, pools: dict) -> dict:
    try:
        url = urlsplit(value)
    except ValueError:
        return {}
    if (
        url.scheme not in {"http", "https"}
        or "$" in value
        or not (peer := _endpoint(url.netloc, 443 if url.scheme == "https" else 80))
        or (url.path and not _path(url.path))
        or url.fragment
    ):
        return {}
    name, port = peer
    upstream = pools.get(name)
    sites = []
    if upstream:
        # Multiple live servers, duplicate declarations and dynamic targets
        # cannot identify one backend without runtime information.
        if ":" in url.netloc or len(upstream) != 1:
            return {}
        file, group = upstream[0]
        servers = [d for d in group.children if d.name == "server" and "down" not in d.args]
        if len(servers) != 1 or len(servers[0].args) < 2:
            return {}
        target = _endpoint(servers[0].args[1], 80)
        if not target:
            return {}
        name, port = target
        sites = [{"file": file, "line": d.line} for d in (group, servers[0])]
    return {"host": name, "port": port, "uri": url.path, "upstream_sites": sites}


def _locations(file, group, directives, pools):
    has_rewrite = any(d.name in {"rewrite", "if", "return"} for d in directives)
    for loc in directives:
        if loc.name != "location" or len(loc.args) < 2:
            continue
        path = loc.args[-1]
        modifier = loc.args[1] if len(loc.args) == 3 else ""
        if path.startswith("@"):
            continue
        literal = modifier in {"", "=", "^~"} and len(loc.args) <= 3 and _path(path)
        passes = [d for d in loc.children if d.name == "proxy_pass"]
        line = passes[0].line if passes else loc.line
        row = {
            "file": file,
            "line": line,
            "group": group,
            "location": path if literal else None,
            "exact": modifier == "=",
            "priority": modifier == "^~",
            "port": None,
            "host": None,
            "sites": [{"file": file, "line": n} for n in dict.fromkeys((loc.line, line))],
        }
        if not literal:
            row["reason"] = "正規表現または動的な location"
        elif has_rewrite or any(
            d.name in {"if", "location", "try_files", "include", "return"} for d in loc.children
        ):
            row["reason"] = "条件分岐または別の転送規則がある"
        elif not passes:
            # An unproxied location still shadows a less specific one.
            row["reason"] = "一致した location に proxy_pass がない"
        elif (
            len(passes) != 1
            or len(passes[0].args) != 2
            or not (dest := _pass(passes[0].args[1], pools))
        ):
            row["reason"] = "転送先が動的または一意に決まらない"
        else:
            row["sites"].extend(dest.pop("upstream_sites"))
            row.update(dest)
            rewrites = [d for d in loc.children if d.name == "rewrite"]
            if rewrites:
                args = rewrites[0].args
                if (
                    len(rewrites) == 1
                    and len(args) == 4
                    and args[3] == "break"
                    and (prefix := re.fullmatch(r"\^(/[\w/-]*)\(\.\*\)\$?", args[1]))
                    and _path(prefix[1])
                    and args[2].endswith("$1")
                    and _path(args[2][:-2])
                ):
                    row["rewrite"] = [prefix[1], args[2][:-2]]
                    row["sites"].append({"file": file, "line": rewrites[0].line})
                else:
                    row["reason"] = "rewrite による変換を特定できない"
        yield row


def nginx(files: dict[str, str], errors: list[str]) -> list[dict]:
    pools: dict = defaultdict(list)
    servers = []
    for file, text in files.items():
        if not file.lower().endswith(".conf") or not re.search(
            r"\b(?:proxy_pass|upstream|location)\s", text
        ):
            continue
        try:
            directives = _parse(text)
        except ValueError:
            errors.append(file)
            continue
        for scope in (directives, *(d.children for d in directives if d.name == "http")):
            for d in scope:
                if d.name == "upstream" and len(d.args) == 2:
                    pools[d.args[1].lower()].append((file, d))
                if d.name == "server":
                    servers.append((file, d.children))
            if any(d.name == "location" for d in scope):
                servers.append((file, scope))
    return [
        row
        for number, (file, directives) in enumerate(servers)
        for row in _locations(file, number, directives, pools)
    ]


def forward(proxies: list[dict], path: str) -> list[dict]:
    """Follow one location per virtual server, preserving ambiguity between servers."""
    path = path.partition("?")[0].partition("#")[0]
    if not _path(path):
        return []
    by_server: dict = defaultdict(list)
    for rule in proxies:
        prefix = rule["location"]
        if prefix is None or (path == prefix if rule["exact"] else path.startswith(prefix)):
            by_server[rule["group"]].append(rule)
    results = []
    for choices in by_server.values():
        literal = [r for r in choices if r["location"]]
        matched = max(literal, key=lambda r: (r["exact"], len(r["location"])), default=None)
        regex = next((r for r in choices if not r["location"]), None)
        if regex and not (matched and (matched["exact"] or matched["priority"])):
            matched = regex
        if not matched:
            continue
        hit = {k: matched[k] for k in ("file", "line", "host", "port", "sites")}
        reason = matched.get("reason")
        if not reason and any(
            r is not matched
            and r["location"] == matched["location"]
            and r["exact"] == matched["exact"]
            for r in literal
        ):
            reason = "同じ location の転送規則が複数ある"
        target = path
        if not reason:
            uri = matched.get("uri")
            rewrite = matched.get("rewrite")
            if rewrite and path.startswith(rewrite[0]):
                target = rewrite[1] + path[len(rewrite[0]) :]
            elif uri:
                target = uri + path[len(matched["location"]) :]
            if not _path(target):
                reason = "転送後のパスを特定できない"
        if reason:
            hit.update(reason=reason, path=None, host=None, port=None)
        else:
            hit["path"] = target
        results.append(hit)
    return results
