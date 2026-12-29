"""Keep the source checkout's local browser assets in sync across Git updates."""

import hashlib
import os
import subprocess
from pathlib import Path


def digest(paths: list[Path], base: Path) -> str:
    result = hashlib.sha256()
    for path in sorted(paths):
        result.update(path.relative_to(base).as_posix().encode())
        result.update(b"\0")
        result.update(hashlib.sha256(path.read_bytes()).digest())
    return result.hexdigest()


def ensure_ui(dist: Path, *, force=False) -> None:
    # Only the tool's own checkout may trigger a build, never the analysis target.
    if dist.parent.parent.name != "src":
        return
    frontend = dist.parents[2] / "frontend"
    if not (frontend / "package.json").is_file():
        return
    files = [p for p in (frontend / "src").rglob("*") if p.is_file()]
    files.extend(frontend / name for name in ("package.json", "package-lock.json", "tsconfig.json"))
    assets = [dist / "app.js", dist / "app.css"]
    entry = frontend / "cli.mjs"
    if entry.is_file():
        files.append(entry)
        assets.append(dist / "cliSnapshot.js")
    for name in ("share_policy.json", "physical_relays.json"):
        shared = dist.parent / name
        if shared.is_file():
            files.append(shared)
    guide = frontend.parent / "docs" / "ArchScope-Guide.html"
    files.append(guide)
    assets.append(dist / guide.name)
    inputs = digest(files, frontend.parent)
    stamp = dist / "build.sha256"
    if (
        not force
        and stamp.is_file()
        and all(p.is_file() for p in assets)
        and stamp.read_bytes() == (inputs + digest(assets, dist)).encode()
    ):
        return
    print("Building updated ArchScope Web UI...", flush=True)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm, "run", "build"], cwd=frontend, check=True)
    if (dist / guide.name).read_bytes() != guide.read_bytes():
        raise OSError("Built user guide differs from docs/ArchScope-Guide.html")
    stamp.write_bytes((inputs + digest(assets, dist)).encode())


if __name__ == "__main__":
    ensure_ui(Path(__file__).resolve().parent / "static", force=True)
