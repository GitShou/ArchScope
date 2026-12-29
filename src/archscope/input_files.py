"""Shared file selection for Git snapshots, directory scans and cache fingerprints."""

from pathlib import Path

EXCLUDED_DIRS = {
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
MAX_FILE_BYTES = 4 * 1024**2
IAC_EXTENSIONS = {".tf", ".yaml", ".yml", ".json"}
# Git may omit a recognized file rather than materialize a link or a large blob.
OMISSIONS = ".archscope-omitted"
SNAPSHOT_VERSION = "v2"
MAX_OMISSIONS = 256
MAX_OMISSION_PATH = 300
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
# These package-manager artifacts may dwarf the rest of the configuration.
# Suppress only exact reserved filenames, before either reader's size limit.
DEPENDENCY_LOCKS = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml"}


def iac_candidate(path: Path) -> bool:
    return path.name not in DEPENDENCY_LOCKS and path.suffix.lower() in IAC_EXTENSIONS


def recognized(path: Path) -> bool:
    if path.name in DEPENDENCY_LOCKS:
        return False
    ext = path.suffix.lower()
    return (
        ext in LANGUAGES
        or ext in UNSUPPORTED
        or ext in CONFIG
        or path.name.startswith("Dockerfile.")
        or path.name in {"Dockerfile", "yarn.lock"}
    )


def analysis_file(path: Path) -> bool:
    return recognized(path) or path.suffix.lower() in {".tf", ".tfvars", ".toml", ".ini"}
