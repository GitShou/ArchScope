"""Discover root candidates without loading arbitrary YAML tags or running builds."""

import hashlib
import re


def discover(base):
    candidates = set()
    exclude = {
        ".git",
        ".aws",
        ".venv",
        ".terraform",
        "dist",
        "node_modules",
        "diagram-output",
        "build",
        "__pycache__",
    }
    nested = set()
    for directory, dirs, files in base.walk():
        dirs[:] = [
            d
            for d in dirs
            if d not in exclude
            and not (directory / d).is_symlink()
            and not (directory / d).is_junction()
        ]
        for name in files:
            path = directory / name
            if (
                path.suffix.lower() not in (".tf", ".yaml", ".yml", ".json")
                or path.is_symlink()
                or path.stat().st_size > 4194304
            ):
                continue
            try:
                text = path.read_text(encoding="utf-8-sig")
            except UnicodeError:
                continue
            if path.suffix == ".tf":
                if re.search(
                    r'(?m)^\s*(resource|module|data|variable|output|locals|provider|terraform)\s*["{]',
                    text,
                ):
                    candidates.add(("terraform", directory))
                for child in re.findall(r'(?m)\bsource\s*=\s*"(\.{1,2}/[^"]+)"', text):
                    nested.add((directory / child).resolve())
            elif (
                re.search(r'(?m)^\s*[{,]?\s*["\x27]?Resources["\x27]?\s*:', text)
                and "AWS::" in text
            ):
                candidates.add(("cfn", path))
                from .cfn import local_template

                for line in text.splitlines():
                    if not re.match(r"^\s*TemplateURL\s*:", line):
                        continue
                    for url in re.findall(r"(?:https://|s3://)[\w./-]+", line):
                        rel = local_template(base, directory, url)
                        if rel and base / rel != path:
                            nested.add(base / rel)
                    for leaf in re.findall(r"\$\{\w+\}/([\w.-]+\.ya?ml)", line):
                        if directory / leaf != path:
                            nested.add((directory / leaf).resolve())
                for child in re.findall(r'(?m)^\s*TemplateURL:\s*["\x27]?([\w./-]+\.ya?ml)', text):
                    nested.add((directory / child).resolve())
    roots = []
    for kind, path in sorted(candidates):
        if path in nested:
            continue
        rel = path.relative_to(base).as_posix()
        key = kind + hashlib.sha256(rel.encode()).hexdigest()[:12]
        roots.append({"id": key, "kind": kind, "path": rel})
    return {"roots": roots}
