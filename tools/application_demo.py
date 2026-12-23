"""Stage the files with detected relationships from pinned PHP sources for the local viewer. No downloads or target execution."""

import argparse
import re
import tempfile
import zipfile
from pathlib import Path

from archscope.benchmark import MANIFEST, download, php_graph


def stage(case, root):
    source = download(case, Path(tempfile.gettempdir()) / "archscope-public", True)
    if root.exists():
        raise FileExistsError("Use a new directory")
    graph = php_graph(source, case)
    if graph["diagnostics"]:
        raise ValueError("incomplete")
    selected = {n["source"]["template"] for n in graph["nodes"].values()}
    root.mkdir(parents=True)
    total = count = 0
    with zipfile.ZipFile(source) as archive:
        for f in archive.infolist():
            if not f.filename.endswith(".php"):
                continue
            name = f.filename.partition("/")[2]
            if name not in selected:
                continue
            total += f.file_size
            count += 1
            if (
                not re.fullmatch("[a-zA-Z0-9_./-]+", name)
                or any(
                    x in ("", ".", "..")
                    or x.endswith(".")
                    or re.fullmatch(
                        r"(con|prn|aux|nul|com[0-9]|lpt[0-9])", x.split(".")[0], re.IGNORECASE
                    )
                    for x in name.split("/")
                )
                or total > 192 * 2**20
                or f.file_size > 2**21
                or count > 20000
            ):
                raise ValueError("path or size")
            dest = root / name
            if not dest.resolve().is_relative_to(root):
                raise ValueError("outside root")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(archive.read(f))
    if count != len(selected):
        raise ValueError("count")
    print(case["id"], count, flush=True)


if __name__ == "__main__":
    cases = {c["id"]: c for c in MANIFEST["cases"] if "php_files" in c}
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=cases)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    stage(cases[args.case], args.directory.resolve())
