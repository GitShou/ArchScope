"""Frozen Windows entry point. Never run the source checkout's build scripts."""

import multiprocessing
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    multiprocessing.freeze_support()
    if Path(sys.executable).name.lower() == "archscopeagent.exe":
        from archscope.diagram_mcp import main as serve_stdio

        return serve_stdio()

    # hcl2's default parser cache sits next to its source files. Never write to
    # an installed release or load a cache left by another version.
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
            sys.argv.append("--open-browser")
        return web()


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
    for service in {v[0] for v in SOURCES.values()} | {"sts", "bedrock-runtime"}:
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
