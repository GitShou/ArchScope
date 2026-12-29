"""Recognize literal call arguments, never persist credentials, paths or query text."""

import ast
import hashlib
import json
import re
from urllib.parse import urlsplit

import yaml

from .endpoint_patterns import DB, HTTP

SQL = re.compile(r"(?:\w+(?:\.|->))?(?:execute|query|executemany|prepare)")


def literals(ext, text):
    if ext == ".py":
        # AST columns count UTF-8 bytes. Index lines once rather than splitting the
        # whole source for every literal argument via ast.get_source_segment().
        lines = text.encode().replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
        for call in ast.walk(ast.parse(text)):
            if (
                isinstance(call, ast.Call)
                and call.args
                and isinstance(call.args[0], ast.Constant)
                and isinstance(call.args[0].value, str)
            ):
                fn = call.func
                if fn.lineno == fn.end_lineno and (
                    isinstance(fn, ast.Name)
                    or (isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name))
                ):
                    name = lines[fn.lineno - 1][fn.col_offset : fn.end_col_offset].decode()
                    yield name, call.args[0].value, call.lineno
        return
    import tree_sitter_javascript as js
    import tree_sitter_php as php
    import tree_sitter_typescript as ts
    from tree_sitter import Language, Node, Parser

    def source_bytes(part: Node) -> bytes:
        # This tree is parsed from bytes and never edited, so it retains the source.
        value = part.text
        assert value is not None
        return value

    tree = Parser(
        Language(
            {".ts": ts.language_typescript, ".js": js.language, ".php": php.language_php}[ext]()
        )
    ).parse(text.encode())
    pending = [tree.root_node]
    while pending:
        node = pending.pop()
        pending.extend(reversed(node.named_children))
        if ext == ".php" and node.type in {"assignment_expression", "function_call_expression"}:
            # Only literal WordPress and Moodle settings; ignore dynamic expressions.
            match = re.fullmatch(
                r"""(?:define\s*\(\s*(['"])DB_HOST\1\s*,\s*(['"])([a-zA-Z0-9.-]+)(?::\d+)?\2\s*\)|\$CFG\s*->\s*dbhost\s*=\s*(['"])([a-zA-Z0-9.-]+)\4)""",
                source_bytes(node).decode(),
            )
            if match:
                yield "dbhost", match[3] or match[5], node.start_point.row + 1
        if node.type not in {
            "call_expression",
            "function_call_expression",
            "member_call_expression",
            "object_creation_expression",
            "new_expression",
        }:
            continue
        func = (
            node.child_by_field_name("function")
            or node.child_by_field_name("name")
            or node.child_by_field_name("constructor")
        )
        if node.type == "object_creation_expression" and node.named_children:
            func = node.named_children[0]
        args = next((x for x in node.named_children if x.type == "arguments"), None)
        if ext == ".php" and func and args and args.named_children:
            name = source_bytes(func).decode().lstrip("\\")
            if node.type == "function_call_expression" and name in (
                "mysqli_real_connect",
                "mysqli_connect",
            ):
                yield "php_signal", "DB", node.start_point.row + 1
            if node.type == "member_call_expression" and name == "real_connect":
                yield "php_signal", "DB", node.start_point.row + 1
            if node.type == "function_call_expression" and (
                name == "curl_exec" or name.startswith("wp_") and HTTP.fullmatch(name)
            ):
                first = args.named_children[0]
                if (
                    name == "curl_exec"
                    or not first.named_children
                    or first.named_children[0].type not in ("string", "encapsed_string")
                    or b"$" in source_bytes(first)
                ):
                    yield "php_signal", "HTTP", node.start_point.row + 1
        if not func or not args or not args.named_children:
            continue
        val = args.named_children[0]
        if val.type == "argument" and val.named_children:
            val = val.named_children[0]
        if val.type not in ("string", "encapsed_string"):
            continue
        raw = source_bytes(val).decode()
        if "$" not in raw and "\\" not in raw:
            name = source_bytes(func).decode().lstrip("$")
            if (
                ext == ".php"
                and name in ("PDO", "\\PDO")
                and node.type == "object_creation_expression"
            ):
                dsn = re.fullmatch(r"(mysql|pgsql):(.+)", raw[1:-1], re.IGNORECASE)
                if dsn:
                    hosts = [
                        s.split("=", 1)[1].strip()
                        for s in dsn[2].split(";")
                        if s.strip().lower().startswith("host=")
                    ]
                    if len(hosts) == 1 and re.fullmatch(r"[a-zA-Z0-9.-]+", hosts[0]):
                        yield (
                            "PDO",
                            ("mysql" if dsn[1].lower() == "mysql" else "postgres")
                            + "://"
                            + hosts[0],
                            node.start_point.row + 1,
                        )
                    continue
            yield name, raw[1:-1], node.start_point.row + 1


def configuration(ext, text):
    data = json.loads(text) if ext == ".json" else yaml.load(text, Loader=yaml.BaseLoader)
    if isinstance(data, dict):
        # A template's metadata, examples and deployment outputs are not application calls.
        resources = data.get("Resources")
        if "AWSTemplateFormatVersion" in data or (
            isinstance(resources, dict)
            and any(
                isinstance(item, dict)
                and isinstance(item.get("Type"), str)
                and "::" in item["Type"]
                for item in resources.values()
            )
        ):
            return
    pending = [data]
    seen: set[int] = set()
    while pending and len(seen) < 1024:
        obj = pending.pop()
        if not isinstance(obj, dict) or id(obj) in seen:
            continue
        seen.add(id(obj))
        for key, val in obj.items():
            if isinstance(val, dict):
                pending.append(val)
            if (
                isinstance(key, str)
                and isinstance(val, str)
                and key.lower()
                in {"base_url", "api_url", "database_url", "endpoint", "dsn", "baseurl", "jdbc_url"}
            ):
                yield "config", val, None


def scan(path, text, vertex, connect, nodes):
    from .analysis_cache import file_facts

    facts = file_facts(
        ("endpoint", path.suffix.lower(), hashlib.sha256(text.encode()).digest()),
        lambda: list(extract(path, text)),
    )
    for config, kind, label, line, host_key in facts:
        source = vertex("Code::Config" if config else "Code::Source", path.name)
        dest = vertex("Endpoint::" + kind, label, line)
        if host_key:
            nodes[dest]["host_key"] = host_key
        connect(source, dest, kind)


def extract(path, text):
    ext = path.suffix.lower()
    if ext in {".json", ".yaml", ".yml"}:
        if not re.search(
            r"(?i)\b(?:base_url|api_url|database_url|endpoint|dsn|baseurl|jdbc_url)\b", text
        ):
            return
        rows = configuration(ext, text)
    elif ext == ".sql":
        rows = (("execute", line.strip(), i) for i, line in enumerate(text.splitlines(), 1))
    elif ext == ".php":
        if not re.search(
            r"(?i)dbhost|db_host|(?:wp_(?:safe_)?remote_(?:get|post|request)|curl_exec|curl_init|mysqli_connect|real_connect|file_get_contents|PDO|execute|query|prepare)\s*\(",
            text,
        ):
            return
        rows = literals(ext, text)
    else:
        if not re.search(
            r"(?i)https?://|dbhost|db_host|pgsql|postgres|mysql|sqlite|mongodb|redis|(?:execute|query|prepare)\s*\(",
            text,
        ):
            return
        rows = literals(ext, text)
    seen = set()
    for fn, val, line in rows:
        if len(val) > 8192:
            continue
        if fn == "php_signal":
            kind = val
            label = val + " (動的)"
            host = ""
        elif fn == "dbhost":
            host = val.lower()
            if len(host) > 253:
                continue
            kind = "DB"
            label = "DB " + hashlib.sha256(host.encode()).hexdigest()[:10]
        elif SQL.fullmatch(fn) and (
            match := re.match(r"\s*(SELECT|UPDATE|INSERT|DELETE|MERGE)\b", val, re.IGNORECASE)
        ):
            kind = "SQL"
            label = match[1].upper()
            host = ""
        else:
            if fn != "config" and not HTTP.fullmatch(fn) and not DB.fullmatch(fn):
                continue
            parsed = urlsplit(val.removeprefix("jdbc:"))
            proto = parsed.scheme
            if proto in {"http", "https"} and not DB.fullmatch(fn):
                kind = "HTTP"
            elif proto in {
                "postgres",
                "postgresql",
                "mysql",
                "mongodb",
                "redis",
                "rediss",
                "sqlserver",
            } and not HTTP.fullmatch(fn):
                kind = "DB"
            else:
                continue
            host = parsed.hostname or ""
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
                continue
            label = proto.upper() + " " + hashlib.sha256(host.encode()).hexdigest()[:10]
        if (kind, label) in seen:
            continue
        seen.add((kind, label))
        yield (
            fn == "config",
            kind,
            label,
            line,
            hashlib.sha256(host.rstrip(".").encode()).hexdigest() if host else None,
        )


def correlate(graph: dict) -> None:
    from .integration import integrate

    index: dict = {}
    for ident, n in graph["nodes"].items():
        if n.get("dns_key"):
            index.setdefault(n["dns_key"], []).append(ident)
        if n["type"] != "CI::Kubernetes::Service":
            continue
        ns, name = n["logical_id"].split("/", 1)
        for host in [name + "." + ns + ".svc", name + "." + ns + ".svc.cluster.local"]:
            index.setdefault(hashlib.sha256(host.encode()).hexdigest(), []).append(ident)
    for key, n in graph["nodes"].items():
        choices = index.get(n.get("host_key"), [])
        if len(choices) == 1 and (
            n["type"] == "CI::Endpoint::HTTP"
            or graph["nodes"][choices[0]]["type"]
            not in {
                "AWS::ApiGateway::DomainName",
                "AWS::ApiGatewayV2::DomainName",
                "aws_apigatewayv2_domain_name",
                "aws_api_gateway_domain_name",
            }
        ):
            graph["edges"].append(
                {
                    "id": "endpoint-" + key,
                    "source_id": key,
                    "target_id": choices[0],
                    "kind": "SERVICE_DNS",
                    "status": "conditional",
                    "origin": "automatic",
                    "rule_id": "service.dns",
                    "operation": None,
                    "evidence_ids": [],
                }
            )
    integrate(graph)
