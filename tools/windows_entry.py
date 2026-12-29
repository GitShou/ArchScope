"""Frozen Windows entry point. Never run the source checkout's build scripts."""

import multiprocessing
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def run(root: Path) -> int | None:
    from archscope.portable import verify

    version = verify(root)
    if sys.argv[1:] == ["--verify"]:
        print(f"ArchScope {version} portable OK")
        return 0
    if sys.argv[1:2] == ["--mcp"]:
        from archscope.diagram_mcp import main as serve_stdio

        del sys.argv[1]
        return serve_stdio()

    from archscope.data_paths import configure_portable

    if sys.argv[1:] != ["--check-runtime"]:
        configure_portable(root / "data")

    # hcl2's default parser cache sits next to its source files. Never write to
    # the portable runtime or load a cache left by another version.
    from hcl2 import parser as hcl_parser

    with TemporaryDirectory(prefix="archscope-parser-") as scratch:
        hcl_parser.PARSER_FILE = Path(scratch) / "parser.bin"
        if sys.argv[1:2] == ["--cli"]:
            from archscope.cli import main as cli

            if sys.argv[2:3] == ["html"]:
                print(
                    "Use the Web UI for HTML output, or run archscope html in Linux CI.",
                    file=sys.stderr,
                )
                return 2
            del sys.argv[1]
            return cli()
        if sys.argv[1:] == ["--check-runtime"]:
            check_runtime()
            return 0

        from archscope.web import main as web

        if len(sys.argv) == 1:
            print("ブラウザーが開かない場合は、起動後に http://127.0.0.1:8765/ を開いてください。")
            print("終了するにはこの画面で Ctrl+C を押してください。", flush=True)
            sys.argv.append("--open-browser")
        return web()


def main():
    multiprocessing.freeze_support()
    root = Path(sys.executable).resolve().parent
    if len(sys.argv) != 1:
        return run(root)

    # Explorer closes the console as soon as a startup error ends the process.
    import ctypes
    import sqlite3

    try:
        if not sys.stdout.isatty():
            sys.stdout.reconfigure(errors="replace")
        print("ArchScope を起動しています…", flush=True)
        return run(root)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code in (None, 0, 130):
            return exc.code
        message = (
            "ArchScope を起動できませんでした。\n"
            "ZIP を書き込み可能なフォルダーにすべて展開してください。\n"
            "すでに起動している場合は、先に終了してください。"
        )
        ctypes.windll.user32.MessageBoxW(None, message, "ArchScope", 0x10)
        return 1


def check_runtime():
    from io import BytesIO

    import tree_sitter_javascript
    import tree_sitter_php
    import tree_sitter_typescript
    from botocore.session import Session
    from docx import Document
    from hcl2 import loads
    from pptx import Presentation
    from reportlab.pdfgen.canvas import Canvas
    from tree_sitter import Language
    from xlsxwriter import Workbook

    from archscope import web
    from archscope.catalog import SOURCES

    static = Path(web.__file__).parent / "static"
    for name in ("app.js", "app.css", "ArchScope-Guide.html"):
        asset = static / name
        if not asset.is_file() or not asset.stat().st_size:
            raise RuntimeError(f"UI asset unavailable: {name}")
    sdk = Session()
    for service in {v[0] for v in SOURCES.values()} | {"sts", "sso", "sso-oidc", "bedrock-runtime"}:
        sdk.get_service_model(service)
    for lang in (
        tree_sitter_php.language_php,
        tree_sitter_typescript.language_typescript,
        tree_sitter_javascript.language,
    ):
        Language(lang())
    loads('resource "aws_s3_bucket" "check" {}')
    doc = Document()
    doc.add_paragraph("test")
    doc.save(BytesIO())
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[0])
    deck.save(BytesIO())
    with Workbook(BytesIO(), {"in_memory": True}) as book:
        book.add_worksheet().write(0, 0, "test")
    pdf = Canvas(BytesIO())
    pdf.drawString(0, 0, "test")
    pdf.save()
    print(f"OK: UI, guide, {len(SOURCES)} AWS types (offline), HCL, syntax parsers, Office, PDF")


if __name__ == "__main__":
    raise SystemExit(main())
