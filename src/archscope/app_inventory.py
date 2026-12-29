"""Per-worktree application input accounting. Only derived facts enter the analysis cache."""

import json
import re
from collections import Counter
from functools import cached_property
from pathlib import PurePosixPath

from .diagnostic_records import issue_key
from .input_files import (
    CONFIG,
    LANGUAGES,
    MAX_OMISSION_PATH,
    MAX_OMISSIONS,
    OMISSIONS,
    SNAPSHOT_VERSION,
    UNSUPPORTED,
    WEB,
    recognized,
)
from .integration_sources import token
from .php_monolith import PhpSources

TECH = {
    "next": "Next.js",
    "react": "React",
    "@mui/material": "MUI",
    "@emotion/react": "Emotion",
    "@emotion/styled": "Emotion",
    "zustand": "Zustand",
    "swr": "SWR",
    "react-hook-form": "React Hook Form",
    "dexie": "Dexie",
    "storybook": "Storybook",
    "eslint": "ESLint",
    "express": "Express",
    "helmet": "Helmet",
    "pg": "PostgreSQL",
    "postgres": "PostgreSQL",
    "mongodb": "MongoDB",
    "mongoose": "MongoDB",
    "redis": "Redis",
    "ioredis": "Redis",
    "@valkey/valkey-glide": "Valkey",
    "aws-sdk": "AWS SDK v2",
    "log4js": "Log4js",
    "log4j": "Log4j",
    "jest": "Jest",
    "@a2a-js/sdk": "A2A JS",
    "a2a-js": "A2A JS",
    "typescript": "TypeScript",
    "axios": "axios",
    "swagger-ui-express": "Swagger UI",
}
_TEST = re.compile(
    r"(?:^|/)(?:__tests__|__mocks__|fixtures|tests?|stories)/|(?:^|\.)(?:test|spec|stories|story|d)\.[^./]+$",
    re.IGNORECASE,
)
_MAX_BYTES = 32 * 1024 * 1024
_MAX_FILES = 4096


def technologies(raw):
    try:
        package = json.loads(raw)
    except (ValueError, RecursionError):
        return set()
    found = {"Node.js"}
    if not isinstance(package, dict):
        return found
    if str(package.get("packageManager", "")).startswith("yarn@"):
        found.add("Yarn")
    for field in ("dependencies", "devDependencies", "peerDependencies"):
        section = package.get(field)
        if not isinstance(section, dict):
            continue
        for name in section:
            if name in TECH:
                found.add(TECH[name])
            if name.startswith("@aws-sdk/"):
                found.add("AWS SDK v3")
            if name.startswith("@storybook/"):
                found.add("Storybook")
    return found


class Inventory:
    def __init__(self, repository: str):
        self.repository = repository
        self.php = PhpSources()
        self.files: dict[str, str] = {}
        self.states: dict[str, tuple[str, str]] = {}
        self.issues: dict[str, list[dict]] = {}
        self.issue_counts: Counter[str] = Counter()
        self.failed_files: set[str] = set()
        self.tech: set[str] = set()
        self.remaining = _MAX_BYTES
        self.limited = False
        self.omitted_files: dict[str, str] = {}
        self.omissions_incomplete = False

    def issue(self, file, reason, category="other"):
        self.issue_counts[category] += 1
        group = self.issues.setdefault(category, [])
        if len(group) < 100:
            group.append({"file": file, "reason": reason, "category": category})

    def examples(self) -> list[dict]:
        # Keep a bounded sample with room for every cause, even after thousands
        # of test files. Redistribute unused slots in order of impact.
        groups = [
            self.issues[k]
            for k in ("failed", "unsupported", "other", "excluded")
            if k in self.issues
        ]
        if not groups:
            return []
        limit = 100 // len(groups)
        selected = [row for group in groups for row in group[:limit]]
        remaining = [row for group in groups for row in group[limit:]]
        return selected + remaining[: 100 - len(selected)]

    def omissions(self, base):
        """Use only bounded display metadata. Never open a path listed in the marker."""
        if base.parent.name != SNAPSHOT_VERSION or not re.fullmatch(
            r"(?:[a-f0-9]{40}|[a-f0-9]{64})", base.name
        ):
            return
        marker = base / OMISSIONS
        try:
            if marker.is_symlink():
                raise ValueError
            if not marker.exists():
                return
            if not marker.is_file():
                raise ValueError
            with marker.open("rb") as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError
            record = json.loads(raw)
            files = record["files"]
            if not isinstance(files, dict) or len(files) > MAX_OMISSIONS:
                raise ValueError
            for rel, kind in files.items():
                path = PurePosixPath(rel)
                if (
                    kind not in ("link", "size")
                    or len(rel) > MAX_OMISSION_PATH
                    or not rel.isprintable()
                    or path.is_absolute()
                    or ".." in path.parts
                    or ":" in rel
                    or "\\" in rel
                ):
                    raise ValueError
                # Terraform is not an application language. Keep validated
                # omissions independently for the IaC discovery pass.
                self.omitted_files[rel] = kind
                if rel not in self.states:
                    self.include(path, rel, omitted=kind)
            if record["truncated"] is not False:
                raise ValueError
        except InterruptedError:
            raise
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            self.omissions_incomplete = True
            self.exclude(OMISSIONS, "Git の除外記録が不完全または上限超過")

    def include(self, path, rel, *, omitted=None):
        ext = path.suffix.lower()
        if ext in UNSUPPORTED:
            self.states[rel] = (UNSUPPORTED[ext], "unsupported")
            self.issue(rel, "未対応の言語・拡張子", "unsupported")
            return False
        if path.name == "yarn.lock":
            self.tech.add("Yarn")
            return False
        if not recognized(path):
            return False
        if ext in LANGUAGES:
            self.states[rel] = (LANGUAGES[ext], "analyzed")
        if omitted == "link" or (not omitted and (path.is_symlink() or not path.is_file())):
            self.exclude(rel, "リンクまたは通常ファイル以外")
            return False
        if ext in WEB and (_TEST.search(rel) or rel.endswith(".d.ts")):
            self.exclude(rel, "テスト・Storybook・型定義")
            return False
        if omitted == "size":
            self.exclude(rel, "ファイル容量の上限")
            return False
        return True

    def exclude(self, rel, reason):
        if "上限" in reason:
            self.limited = True
        if rel in self.states:
            self.states[rel] = (self.states[rel][0], "excluded")
        self.issue(rel, reason, "other" if "上限" in reason or "不完全" in reason else "excluded")

    def fail(self, rel):
        if rel in self.states:
            self.states[rel] = (self.states[rel][0], "failed")
        if rel not in self.failed_files:
            self.issue(rel, "読み込み・構文解析に失敗", "failed")
            self.failed_files.add(rel)

    def capture(self, path, rel, text):
        ext = path.suffix.lower()
        self.php.capture(rel, ext, text)
        if ext not in WEB and ext not in CONFIG and not path.name.startswith("Dockerfile"):
            return
        if path.name == "package.json":
            self.tech.update(technologies(text))
        if path.name.startswith("Dockerfile"):
            self.tech.add("Docker")
        if path.name == "nginx.conf" or (ext == ".conf" and "proxy_pass" in text):
            self.tech.add("nginx")
        if (
            ext in CONFIG
            and ext != ".conf"
            and re.search(r"""(?m)^\s*["']?openapi["']?\s*:""", text)
        ):
            self.tech.add("OpenAPI")
        size = len(text.encode())
        if size > self.remaining or len(self.files) >= _MAX_FILES:
            self.exclude(rel, "アプリ解析のファイル数・容量上限")
            return
        self.remaining -= size
        self.files[rel] = text

    @cached_property
    def compose(self):
        from .app_compose import Compose

        return Compose(self.files)

    def finish(self, warnings):
        from . import app_deployment, client_analysis, server_analysis

        web = {k: v for k, v in self.files.items() if PurePosixPath(k).suffix.lower() in WEB}
        configs = {k: v for k, v in self.files.items() if k.endswith((".json", ".yaml", ".yml"))}
        client = client_analysis.analyze(
            {**web, **{k: v for k, v in configs.items() if PurePosixPath(k).name == "package.json"}}
        )
        server = server_analysis.analyze({**web, **configs})
        php_flows = self.php.finish()
        if self.php.definitions and self.php.limited:
            self.issue("", "PHP の呼び出し・表の追跡上限")
            self.limited = True
        deploy = app_deployment.analyze(
            self.files, listeners=server.get("listeners", ()), compose=self.compose
        )
        if self.compose.documents:
            self.tech.add("Docker Compose")
        server.pop("listeners", None)
        for result in (client, server, deploy):
            if result.get("errors"):
                self.limited = True
            errors = set(result.get("errors", ()))
            for issue in result.get("issues", ()):
                failed = issue["file"] in errors
                self.issue(issue["file"], issue["reason"], "failed" if failed else "other")
                if failed:
                    self.failed_files.add(issue["file"])
                if "上限" in issue["reason"]:
                    self.limited = True
            for file in result.get("errors", ()):
                self.fail(file)
        for issue in warnings:
            if issue.get("scope") in self.states:
                self.fail(issue["scope"])
        if self.limited or any(
            status == "failed" and PurePosixPath(k).suffix.lower() in WEB
            for k, (_, status) in self.states.items()
        ):
            warnings.append(
                {"code": "APPLICATION_INCOMPLETE", "severity": "warning", "scope": self.repository}
            )
        if any(not route.get("next") for route in server.get("routes", ())):
            self.tech.add("Express")
        if server.get("specs"):
            self.tech.add("OpenAPI")
        self.tech.update(client.get("technologies", ()))
        for op in server.get("operations", ()):
            if op.get("service"):
                self.tech.add(op["service"])
        # Project-scoped joins only compare selectors. Never cache literal AWS identifiers.
        for row in [
            *server.get("operations", ()),
            *(step for route in server.get("routes", ()) for step in route["steps"]),
        ]:
            target = row.pop("target", None)
            if target:
                row["target_hash"] = token(target)
            name = row.pop("env", None)
            if name:
                row["env_hash"] = token(name)
        services = Counter(
            c["service"].lower() for c in deploy.get("containers", ()) if c.get("service")
        )
        for record in deploy.get("containers", ()):
            if record.get("service"):
                service = record.pop("service").lower()
                if services[service] == 1:
                    record["service_hash"] = token(service)
                else:
                    record.setdefault("reason", "同名の Compose サービスが複数あります")
        return {
            "report": self.report(),
            "client": client,
            "server": server,
            "php_flows": php_flows,
            "deploy": deploy,
            "sources": [p for p, (_, state) in self.states.items() if state == "analyzed"],
        }

    def report(self) -> dict:
        counts: dict[str, Counter] = {}
        for language, status in self.states.values():
            counts.setdefault(language, Counter())[status] += 1
        return {
            "id": self.repository,
            "technologies": sorted(self.tech),
            "languages": [
                {
                    "language": name,
                    "total": c.total(),
                    **{key: c[key] for key in ("analyzed", "excluded", "failed", "unsupported")},
                }
                for name, c in sorted(counts.items())
            ],
            "issues": self.examples(),
            "issue_counts": dict(self.issue_counts),
            **(
                {
                    "unsupported_key": issue_key(
                        path for path, (_, status) in self.states.items() if status == "unsupported"
                    )
                }
                if self.issue_counts["unsupported"]
                else {}
            ),
            "no_connections": 0,
        }
