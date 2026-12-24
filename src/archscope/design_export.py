"""Render only an explicit display projection. Never load source, settings or AWS metadata."""

import sqlite3
from contextlib import closing
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException, Response

from . import diagram_revision
from .design_data import Document
from .diagram_model import RunId

MIME = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "zip": "application/zip",
}


def render(data: Document) -> bytes:
    from .design_render import report, slides, spreadsheet, word

    writers = {"xlsx": spreadsheet, "pdf": report, "pptx": slides, "docx": word}
    if data.format != "zip":
        return writers[data.format](data)
    buf = BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as archive:
        for ext, write in writers.items():
            archive.writestr("archscope." + ext, write(data))
    return buf.getvalue()


def register(app, db, scope, view_key):
    from threading import BoundedSemaphore

    gate = BoundedSemaphore(1)

    @app.post("/api/runs/{run_id}/documents")
    def download(run_id: RunId, data: Document):
        with closing(sqlite3.connect(db)) as conn:
            row = conn.execute(
                "SELECT partial FROM runs WHERE scope=? AND id=?", (scope, run_id)
            ).fetchone()
            if not row:
                raise HTTPException(404, "解析結果がありません")
        data._partial = bool(row[0])
        for d in data.diagrams:
            if d.saved and not diagram_revision.current(
                db, scope, view_key, dict(d.saved.model_dump(), run_id=run_id)
            ):
                raise HTTPException(409, "図が更新されています。読み直して追加してください。")
        if not gate.acquire(blocking=False):
            raise HTTPException(409, "設計資料を作成中です。完了後に再実行してください。")
        try:
            content = render(data)
        finally:
            gate.release()
        return Response(
            content,
            media_type=MIME[data.format],
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="archscope.{data.format}"',
            },
        )
