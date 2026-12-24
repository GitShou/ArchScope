"""Per-worktree application input accounting. Only derived facts enter the analysis cache."""

import json
import re
from collections import Counter
from pathlib import Path, PurePosixPath

from .integration_sources import token

WEB = {
    ".tsx": "TSX",
    ".jsx": "JSX",
    ".ts": "TypeScript",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
}
LANGUAGES = {**WEB, ".php": "PHP", ".py": "Python", ".sql": "SQL"}
UNSUPPORTED = {
    ".java": "Java",
    ".kt": "Kotlin",
    ".go": "Go",
    ".cs": "C#",
    ".rb": "Ruby",
    ".rs": "Rust",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".scala": "Scala",
    ".c": "C",
    ".cpp": "C++",
    ".swift": "Swift",
    ".mts": "TypeScript (.mts)",
    ".cts": "TypeScript (.cts)",
    ".dart": "Dart",
}
CONFIG = {".yaml", ".yml", ".json", ".conf", ".sh", ".ps1"}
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


def recognized(path: Path) -> bool:
    ext = path.suffix.lower()
    return (
        ext in LANGUAGES
        or ext in UNSUPPORTED
        or ext in CONFIG
        or path.name.startswith("Dockerfile.")
        or path.name in {"Dockerfile", "yarn.lock"}
    )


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
        self.files: dict[str, str] = {}
        self.states: dict[str, tuple[str, str]] = {}
        self.issues: list[dict] = []
        self.tech: set[str] = set()
        self.remaining = _MAX_BYTES
        self.limited = False

    def issue(self, file, reason):
        if len(self.issues) < 100:
            self.issues.append({"file": file, "reason": reason})

    def include(self, path, rel):
        ext = path.suffix.lower()
        if ext in UNSUPPORTED:
            self.states[rel] = (UNSUPPORTED[ext], "unsupported")
            self.issue(rel, "未対応の言語・拡張子")
            return False
        if path.name == "yarn.lock":
            self.tech.add("Yarn")
            return False
        if not recognized(path):
            return False
        if ext in LANGUAGES:
            self.states[rel] = (LANGUAGES[ext], "analyzed")
        if path.is_symlink() or not path.is_file():
            self.exclude(rel, "リンクまたは通常ファイル以外")
            return False
        if ext in WEB and (_TEST.search(rel) or rel.endswith(".d.ts")):
            self.exclude(rel, "テスト・Storybook・型定義")
            return False
        return True

    def exclude(self, rel, reason):
        if rel in self.states:
            self.states[rel] = (self.states[rel][0], "excluded")
        self.issue(rel, reason)

    def fail(self, rel):
        if rel in self.states:
            self.states[rel] = (self.states[rel][0], "failed")
        if not any(i["file"] == rel for i in self.issues):
            self.issue(rel, "読み込み・構文解析に失敗")

    def capture(self, path, rel, text):
        ext = path.suffix.lower()
        if ext not in WEB and ext not in CONFIG and not path.name.startswith("Dockerfile"):
            return
        if path.name in {"package-lock.json", "npm-shrinkwrap.json"}:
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
        if size > self.remaining or len(self.files) >= 4096:
            self.exclude(rel, "アプリ解析のファイル数・容量上限")
            self.limited = True
            return
        self.remaining -= size
        self.files[rel] = text

    def finish(self, warnings):
        from . import app_deployment, client_analysis, server_analysis

        web = {k: v for k, v in self.files.items() if PurePosixPath(k).suffix.lower() in WEB}
        configs = {k: v for k, v in self.files.items() if k.endswith((".json", ".yaml", ".yml"))}
        client = client_analysis.analyze(web)
        server = server_analysis.analyze({**web, **configs})
        deploy = app_deployment.analyze(self.files, listeners=server.get("listeners", ()))
        server.pop("listeners", None)
        for result in (client, server, deploy):
            if result.get("errors"):
                self.limited = True
            for issue in result.get("issues", ()):
                self.issue(issue["file"], issue["reason"])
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
        if server.get("routes"):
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
        for record in deploy.get("containers", ()):
            if record.get("service"):
                record["service_hash"] = token(record.pop("service").lower())
        return {
            "report": self.report(),
            "client": client,
            "server": server,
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
            "issues": self.issues,
            "no_connections": 0,
        }
