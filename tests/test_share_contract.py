"""Check the same four submitted payloads as the UI against actual Office output."""

import json
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from pydantic import ValidationError

from archscope.design_data import Document
from archscope.design_render import slides, spreadsheet, word

CONTRACT = json.loads(
    (Path(__file__).parents[1] / "frontend/tests/shareContract.json").read_text(encoding="utf-8")
)


def payload(level):
    expected = CONTRACT["levels"][level]
    drawing = {
        **expected,
        "depth": 4,
        "nodes": [dict(n, x=i * 250, y=0) for i, n in enumerate(expected["nodes"])],
        "edges": [dict(e) for e in expected["edges"]],
    }
    return {"level": level, "format": "xlsx", "paper": "A4", "diagrams": [drawing]}


def data_rows(book, index):
    strings = ET.fromstring(book.read("xl/sharedStrings.xml"))
    table = ["".join(s.itertext()) for s in strings]
    sheet = ET.fromstring(book.read(f"xl/worksheets/sheet{index}.xml"))
    rows = sheet.findall(".//{*}sheetData/{*}row")[3:]
    return [[table[int(v.text)] for v in row.findall("{*}c/{*}v")] for row in rows]


def check_forbidden(office, level):
    # Include metadata, relationships and unreferenced strings, not just the visible rows.
    tokens = [
        token
        for rule in CONTRACT["forbidden"]
        if level in rule["levels"]
        for token in rule["tokens"]
    ]
    for path in office.namelist():
        part = office.read(path)
        for token in tokens:
            assert token.encode() not in part, (path, token)


@pytest.mark.parametrize("level", CONTRACT["levels"])
def test_real_workbook_contains_only_agreed_labels_and_links(level):
    document = Document.model_validate(payload(level))
    expected = CONTRACT["levels"][level]
    prefix = "01  " + expected["title"]
    names = {n["id"]: n["name"] for n in expected["nodes"]}
    with ZipFile(BytesIO(spreadsheet(document))) as book:
        assert data_rows(book, 1) == [
            [
                prefix,
                n["id"],
                n["name"],
                n["type"],
                n.get("status", "未照合" if level == "local" else "非収録"),
            ]
            for n in expected["nodes"]
        ]
        assert data_rows(book, 2) == [
            [prefix, e["from"], names[e["from"]], e["to"], names[e["to"]], e["label"], kind]
            for e, kind in zip(expected["edges"], ["条件付き", "推定"], strict=True)
        ]
        assert data_rows(book, 3) == [
            [prefix, n["id"], n["name"], c["instance"], c["key"], c["design"], c["actual"]]
            for n in expected["nodes"]
            for c in n.get("changes", [])
        ]
        check_forbidden(book, level)


@pytest.mark.parametrize("level", CONTRACT["levels"])
@pytest.mark.parametrize(
    "fmt,writer,path",
    [("docx", word, "word/document.xml"), ("pptx", slides, "ppt/notesSlides/notesSlide1.xml")],
)
def test_document_and_speaker_notes_follow_the_same_policy(level, fmt, writer, path):
    document = Document.model_validate(dict(payload(level), format=fmt))
    expected = CONTRACT["levels"][level]
    with ZipFile(BytesIO(writer(document))) as office:
        text = "\n".join(ET.fromstring(office.read(path)).itertext())
        for node in expected["nodes"]:
            for key in ("id", "name", "type"):
                assert node[key] in text
        for edge in expected["edges"]:
            assert edge["label"] in text
        check_forbidden(office, level)


@pytest.mark.parametrize("field", ["name", "type"])
@pytest.mark.parametrize(("raw", "masked"), CONTRACT["boundaries"])
def test_team_server_rejects_raw_digit_runs_even_if_client_skipped_masking(field, raw, masked):
    data = payload("team")
    node = data["diagrams"][0]["nodes"][0]
    node[field] = masked
    Document.model_validate(data)
    if raw != masked:
        node[field] = raw
        with pytest.raises(ValidationError, match="unmasked account"):
            Document.model_validate(data)


@pytest.mark.parametrize("level", ["team", "external", "public"])
@pytest.mark.parametrize("field", ["id", "title", "status", "changes", "label"])
def test_server_rejects_injected_metadata_or_relations(level, field):
    data = payload(level)
    drawing = data["diagrams"][0]
    local = CONTRACT["levels"]["local"]
    if field == "id":
        # Keep references valid. Even a well-formed non-sequential alias is disallowed.
        drawing["nodes"][0]["id"] = "n9"
        drawing["edges"][0]["to"] = drawing["edges"][1]["from"] = "n9"
    elif field == "title":
        drawing["title"] = local["title"]
    elif field == "label":
        drawing["edges"][1]["label"] = local["edges"][1]["label"]
    else:
        drawing["nodes"][0][field] = local["nodes"][0][field]
    with pytest.raises(ValidationError, match="shared"):
        Document.model_validate(data)
