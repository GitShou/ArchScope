"""Build an offline portable Windows ZIP in a fresh dist subdirectory. No publications."""

import argparse
import json
import os
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from zipfile import ZIP_DEFLATED, ZipFile

from archscope.portable import MANIFEST, VERSION, digest, verify

ROOT = Path(__file__).resolve().parents[1]


def freeze(name, entry, folder, extra):
    work = folder / "build" / name
    work.mkdir(parents=True)
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "PyInstaller",
            "--log-level",
            "WARN",
            "--noupx",
            "--name",
            name,
            "--paths",
            str(ROOT / "src"),
            "--distpath",
            str(folder / "bin"),
            "--workpath",
            str(work),
            "--specpath",
            str(work),
            *extra,
            str(entry),
        ],
        cwd=ROOT,
        check=True,
    )


def notices(app):
    """Copy available notices. A maintainer must review redistribution separately."""
    folder = app / "notices"
    folder.mkdir()
    packages = []
    for distribution in metadata.distributions():
        name = distribution.metadata["Name"]
        if not name or not re.fullmatch(r"[a-zA-Z0-9_.-]+", name):
            continue
        packages.append(f"{name} {distribution.version}")
        for file in distribution.files or []:
            if not any(p.endswith(".dist-info") for p in file.parts):
                continue
            if not file.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                continue
            if file.locate().is_file():
                out = folder / name
                out.mkdir(exist_ok=True)
                (out / file.name).write_bytes(file.read_binary())
    front = ROOT / "frontend"
    for name in json.loads((front / "package.json").read_text("utf-8"))["dependencies"]:
        base = front / "node_modules" / name
        if not base.resolve().is_relative_to(front):
            raise ValueError("external frontend dependency")
        version = json.loads((base / "package.json").read_text("utf-8"))["version"]
        packages.append(f"{name} {version}")
        for file in base.glob("LICENSE*"):
            if file.is_file():
                (folder / f"{name}-{file.name}").write_bytes(file.read_bytes())
    (folder / "build-environment.txt").write_text("\n".join(sorted(packages)), encoding="utf-8")


def assemble(folder, release, version, *, stable_name=False):
    import hcl2

    assets = ROOT / "src" / "archscope"
    guide = ROOT / "docs" / "ArchScope-Guide.html"
    if guide.resolve() != guide or not guide.is_file() or not guide.stat().st_size:
        raise ValueError("Missing or invalid docs/ArchScope-Guide.html")
    include = [
        "--onedir",
        "--add-data",
        f"{guide}:archscope/static",
        "--collect-data",
        "reportlab",
        "--collect-data",
        "lark",
        "--hidden-import",
        "archscope.design_export",
        "--collect-data",
        "docx",
        "--collect-data",
        "pptx",
    ]
    for file in (
        "static/app.js",
        "static/app.css",
        "services.yaml",
        "benchmarks.json",
        "share_policy.json",
        "physical_relays.json",
    ):
        source = assets / file
        if not source.is_file() or source.stat().st_size == 0:
            raise ValueError(f"Missing {file}. Build the UI first.")
        include.extend(["--add-data", str(source) + ":archscope/" + Path(file).parent.as_posix()])
    include.extend(["--add-data", str(Path(hcl2.__file__).parent / "hcl2.lark") + ":hcl2"])
    freeze("ArchScope", ROOT / "tools" / "windows_entry.py", folder, include)
    app = folder / "bin" / "ArchScope"
    bundled = app / "_internal" / "archscope" / "static" / guide.name
    if not bundled.is_file() or digest(bundled) != digest(guide):
        raise ValueError("The Windows application must include the exact offline guide")
    notices(app)
    note = ROOT / "docs" / "windows-start.txt"
    (app / "はじめに.txt").write_bytes(note.read_bytes())
    files = {
        path.relative_to(app).as_posix(): digest(path)
        for path in sorted(app.rglob("*"))
        if path.is_file()
    }
    (app / MANIFEST).write_text(
        json.dumps({"version": version, "files": files}, sort_keys=True), encoding="utf-8"
    )
    verify(app)
    suffix = "" if stable_name else f"-{version}"
    archive = release / f"ArchScope-Portable{suffix}-win-x64.zip"
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=6) as package:
        for name in [*files, MANIFEST]:
            package.write(app / name, f"ArchScope/{name}")
    (release / "SHA256SUMS.txt").write_text(
        f"{digest(archive)}  {archive.name}\n", encoding="ascii"
    )
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--stable-name", action="store_true", help="Use the GitHub Releases filename")
    args = parser.parse_args()
    if os.name != "nt" or not re.fullmatch(VERSION, args.version):
        parser.error("Use Windows and a version like 1.0.0")
    base = ROOT / "dist"
    base.mkdir(exist_ok=True)
    release = Path(mkdtemp(prefix=f"ArchScope-{args.version}-", dir=base))
    with TemporaryDirectory(prefix="archscope-build-") as tmp:
        archive = assemble(Path(tmp), release, args.version, stable_name=args.stable_name)
    print(archive)


if __name__ == "__main__":
    main()
