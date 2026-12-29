"""Non-interactive HTML export. The viewer and its projection ship as one build."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from .analysis import analyze_project

STATIC = Path(__file__).with_name("static")
MODES = (
    "system",
    "aws",
    "network",
    "application",
    "data",
    "external",
    "iam",
    "monitoring",
    "ci",
    "changes",
    "impact",
)


def _saved(args) -> dict:
    from pydantic import TypeAdapter

    from . import diagram_revision, history, project_scope
    from .diagram_model import Diagram

    diagram = TypeAdapter(Diagram).validate_python(args.diagram)
    if diagram == "work" or not args.run or args.run < 1 or args.revision is None:
        raise ValueError("named version required")
    db = args.database.resolve(strict=True)
    # Only an explicit, completed database copy. Never create journals or
    # silently ignore newer committed pages in a WAL.
    if not db.is_file() or any(Path(str(db) + ext).exists() for ext in ("-wal", "-journal")):
        raise ValueError("use an offline copy")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("BEGIN")
        rows = conn.execute(
            "SELECT scope,run_id,mode,repository,instances,diagram FROM diagrams "
            "WHERE run_id=? AND diagram=? LIMIT 2",
            (args.run, diagram),
        ).fetchall()
        if len(rows) != 1:
            raise ValueError("no unique diagram")
        key = diagram_revision.DiagramKey(*rows[0])
        scope = key.scope
        stored = diagram_revision.read(conn, key, project_scope.view_key(scope))
        if stored.state["revision"] != args.revision or key.mode not in range(len(MODES)):
            raise ValueError("revision")
        if args.mode and MODES[key.mode] != args.mode:
            raise ValueError("mode")
        graph = history.read(conn, scope, args.run)
        history._decorate(conn, scope, graph)
        return {
            "graph": graph,
            "mode": key.mode,
            "repository": key.repository,
            "instances": bool(key.instances),
            "roles": stored.notes["roles"],
            **({"edit": stored.edit.model_dump()} if stored.edit is not None else {}),
        }


def _source(args) -> dict:
    if args.database:
        return _saved(args)
    if any(x is not None for x in (args.run, args.diagram, args.revision)):
        raise ValueError("missing database")
    repo = args.repo.resolve(strict=True)
    if not repo.is_dir():
        raise ValueError("repository")
    graph = analyze_project(repo, None)
    graph.pop("_source_bindings", None)
    return {"graph": graph, "mode": MODES.index(args.mode or "system")}


def _node(repo: Path | None) -> Path:
    # Ignore relative PATH entries, even if the shell is in the checkout.
    for entry in os.get_exec_path():
        if not Path(entry).is_absolute():
            continue
        exe = shutil.which("node.exe" if os.name == "nt" else "node", path=entry)
        if exe:
            path = Path(exe).resolve()
            directory = Path(entry).resolve()
            if Path(exe).parent.resolve() != directory:
                continue
            if not repo or not (
                path.is_relative_to(repo.resolve()) or directory.is_relative_to(repo.resolve())
            ):
                return path
    raise FileNotFoundError("Node.js")


def _render(data: dict, repo: Path | None) -> bytes:
    # Read app.js as data. Only the trusted, bundled Node entry point runs.
    # No shell, repository cwd, module search path or inherited NODE_OPTIONS.
    request = {
        "script": (STATIC / "app.js").read_text(encoding="utf-8"),
        "css": (STATIC / "app.css").read_text(encoding="utf-8"),
        **data,
    }
    process = subprocess.run(
        [_node(repo), "--no-addons", STATIC / "cliSnapshot.js"],
        input=json.dumps(request, ensure_ascii=False, allow_nan=False).encode("utf-8"),
        cwd=STATIC,
        env={k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ},
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=120,
        check=True,
    )
    if not process.stdout.startswith(b"<!doctype html>"):
        raise ValueError("HTML")
    return process.stdout


def _new_file(path: Path, contents: bytes) -> None:
    # The CI workspace may already contain untrusted files or symlinks.
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("xb")
    try:
        with stream:
            stream.write(contents)
    except OSError:
        path.unlink(missing_ok=True)
        raise


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="archscope html", allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--repo", type=Path, help="ローカルの静的解析対象")
    source.add_argument("--database", type=Path, help="保存済み履歴のオフラインコピー")
    parser.add_argument("--run", type=int, help="保存済みの解析回")
    parser.add_argument("--diagram", help="名前付き図の ID（d-…）")
    parser.add_argument("--revision", type=int, help="保存済み図の版番号")
    parser.add_argument("--output", type=Path, required=True, help="新規の .html ファイル")
    parser.add_argument("--summary", type=Path, help="件数のみを記録する新規 .json ファイル")
    parser.add_argument("--level", default="team", choices=("local", "team", "external", "public"))
    parser.add_argument("--mode", choices=MODES, help="既定は system または保存済みの図種")
    parser.add_argument("--depth", type=int, default=4, choices=range(1, 5), help="初期 Lv")
    args = parser.parse_args(argv)
    stage = "出力先には未使用の .html と .json を指定してください。"
    try:
        for file, suffix in ((args.output, ".html"), (args.summary, ".json")):
            if file and (
                file.suffix.lower() != suffix
                or os.path.lexists(file)
                or file.parent.resolve() != Path(os.path.abspath(file.parent))
            ):
                raise ValueError("unsafe output")
        stage = (
            "履歴のコピー、解析回、図 ID、版番号と図種を確認してください。"
            if args.database
            else "解析対象と入力条件を確認してください。"
        )
        data = _source(args)
        if data["mode"] > 1 and args.depth != 4:
            stage = "Lv.1〜3 を指定できるのは system と aws です。"
            raise ValueError("depth")
        graph = data["graph"]
        if MODES[data["mode"]] == "changes" and len(graph.get("targets") or ()) > 1:
            stage = "複数の AWS 照合先があるため、差分図は Web で対象を選んで出力してください。"
            raise ValueError("ambiguous comparison")
        diagnostics = graph.get("diagnostics", [])
        counts = {
            "resources": len(graph["nodes"]),
            "edges": len(graph["edges"]),
            "diagnostics": len(diagnostics),
            "warnings": sum(d.get("severity") == "warning" for d in diagnostics),
            "partial": bool(graph.get("metadata", {}).get("partial")),
        }
        summary = json.dumps(counts)
        stage = "選択した図の対象、Node.js と画面のビルドを確認してください。"
        html = _render({**data, "level": args.level, "depth": args.depth}, args.repo)
        stage = "新規ファイルの書き込み先を確認してください。"
        if args.summary:
            _new_file(args.summary, (summary + "\n").encode("utf-8"))
        _new_file(args.output, html)
    except Exception:  # noqa: BLE001 - never expose parser errors, paths or raw data in CI
        print(stage, file=sys.stderr)
        return 2
    print(summary)
    return 0
