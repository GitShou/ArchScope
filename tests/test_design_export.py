"""Exercise actual OOXML and PDF bytes without an Office installation."""

import sqlite3
from contextlib import closing
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from docx import Document as Word
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pptx import Presentation

from archscope import design_export as docs


def sample():
    return {
        "title": "業務基盤",
        "depth": 4,
        "nodes": [
            {
                "id": "n1",
                "name": "=1+1",
                "type": "Lambda",
                "x": 20,
                "y": 300,
                "status": "設定変更",
                "changes": [
                    {"instance": "alias-1", "key": "MemorySize", "design": "128", "actual": "256"}
                ],
            },
            {"id": "n2", "name": "https://example.invalid/", "type": "Queue", "x": 320, "y": 100},
        ],
        "edges": [
            {
                "from": "n1",
                "to": "n2",
                "label": "SendMessage",
                "conditional": True,
                "inferred": True,
            }
        ],
    }


@pytest.fixture
def client(tmp_path):
    db = tmp_path / "data.db"
    with closing(sqlite3.connect(db)) as c, c:
        c.execute("CREATE TABLE runs(scope,id,partial)")
        c.execute("INSERT INTO runs VALUES('app',1,1),('else',2,0)")
    app = FastAPI()
    docs.register(app, db, "app", "view")
    return TestClient(app)


@pytest.mark.parametrize("size", ["A3", "A4"])
def test_office_documents(client, size):
    data = {"diagrams": [sample(), sample()], "format": "zip", "paper": size, "level": "local"}
    response = client.post("/api/runs/1/documents", json=data)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    with ZipFile(BytesIO(response.content)) as z:
        assert len(z.namelist()) == 4
        for ext in ["pptx", "docx", "xlsx"]:
            stream = BytesIO(z.read("archscope." + ext))
            with ZipFile(stream) as office:
                for path in office.namelist():
                    if path.endswith((".xml", ".rels")):
                        xml = office.read(path)
                        ET.fromstring(xml)
                        assert b'TargetMode="External"' not in xml
                if ext == "xlsx":
                    for i in (1, 2, 3):
                        sheet = office.read(f"xl/worksheets/sheet{i}.xml")
                        assert b"<f>" not in sheet and b"<autoFilter" in sheet
                        assert sheet.count(b"<row ") == (7 if i == 1 else 5)
                        assert (b'paperSize="8"' if size == "A3" else b'paperSize="9"') in sheet
                    assert b"=1+1" in office.read("xl/sharedStrings.xml")
                    assert "部分解析" in office.read("xl/sharedStrings.xml").decode()
            stream.seek(0)
            if ext == "docx":
                word = Word(stream)
                assert len(word.tables) == 3 and word.tables[-1].cell(1, 6).text == "256"
                assert (word.sections[0].page_width.mm > 350) == (size == "A3")
            if ext == "pptx":
                slides = Presentation(stream)
                assert len(slides.slides) == 2 and len(slides.slides[0].shapes) == 5
                assert "SendMessage" in slides.slides[0].notes_slide.notes_text_frame.text
                assert (slides.slide_width.mm > 350) == (size == "A3")
        pdf = z.read("archscope.pdf")
        assert pdf.startswith(b"%PDF-") and b"/Count 5" in pdf
        assert (b"1190.55" in pdf) == (size == "A3")


def test_scope_version_and_unsafe_inputs(client):
    drawing = sample()
    data = {"diagrams": [drawing], "format": "xlsx", "paper": "A4", "level": "public"}

    def send(run=1):
        return client.post(f"/api/runs/{run}/documents", json=data).status_code

    assert send() == 422
    del drawing["nodes"][0]["changes"]
    assert send() == 422
    drawing["title"] = "構成図"
    drawing["nodes"][0].pop("status")
    for n in drawing["nodes"]:
        n["name"] = n["type"] = "Lambda"
    drawing["edges"][0]["label"] = "接続"
    assert send(2) == 404
    assert send() == 200
    drawing["saved"] = {
        "mode": 0,
        "diagram": "work",
        "view_key": "foreign",
        "repository": "",
        "instances": False,
        "revision": 0,
        "context": "a" * 64,
    }
    assert send() == 409
    del drawing["saved"]
    drawing["edges"][0]["to"] = "n3"
    assert send() == 422
    drawing["edges"][0]["to"] = "n1"
    drawing["nodes"][0]["name"] = "\x00"
    assert send() == 422
    drawing["nodes"][0]["name"] = "ok"
    drawing["nodes"][0]["profile"] = "never"
    assert send() == 422


def test_format_size_limits():
    d = sample()
    d["nodes"] = [dict(d["nodes"][1], id=f"n{i}") for i in range(1, 252)]
    data = {"diagrams": [d], "format": "xlsx", "paper": "A4", "level": "local"}
    assert docs.Document.model_validate(data)
    with pytest.raises(ValueError):
        docs.Document.model_validate(dict(data, format="pptx"))


@pytest.mark.parametrize("field", ["name", "type", "status", "label", "title"])
def test_untrusted_public_projection(field):
    d = sample()
    d["title"] = "構成図"
    d["nodes"][0].pop("status")
    d["nodes"][0].pop("changes")
    for n in d["nodes"]:
        n["type"] = n["name"] = "AWS"
    d["edges"][0]["label"] = "接続"
    body = {"diagrams": [d], "format": "pdf", "paper": "A4", "level": "public"}
    assert docs.Document.model_validate(body)
    target = d if field == "title" else d["edges"][0] if field == "label" else d["nodes"][0]
    target[field] = "secret"
    with pytest.raises(ValueError):
        docs.Document.model_validate(body)


def test_masked_numeric_name_is_accepted_for_team_only(client):
    d = sample()
    d["title"] = "構成図"
    d["nodes"][0].pop("changes")
    d["nodes"][0].pop("status")
    body = {"diagrams": [d], "format": "xlsx", "paper": "A4", "level": "team"}
    d["nodes"][0]["name"] = "Data********120000000000"
    assert client.post("/api/runs/1/documents", json=body).status_code == 422
    d["nodes"][0]["name"] = "Data********0000"
    assert client.post("/api/runs/1/documents", json=body).status_code == 200
