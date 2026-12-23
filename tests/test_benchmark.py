import zipfile

import pytest

from archscope import benchmark as b


def test_compare(tmp_path):
    args = ["--suite", "large", "--size", "10", "--output", str(tmp_path), "--offline"]
    assert b.main(["run", *args]) == 0
    assert b.main(["compare", *args]) == 2
    assert b.main(["run", *args]) == 0
    assert b.main(["compare", *args]) == 0
    assert b.main(["run", *args, "--size", "12"]) == 0
    assert b.main(["compare", *args]) == 2


def test_grade():
    graph = {
        "nodes": {"a": {"logical_id": "A"}, "b": {"logical_id": "B"}},
        "edges": [
            {"source_id": "a", "target_id": "b", "kind": "DEPENDENCY", "status": "confirmed"}
        ],
    }
    gold = {"nodes": ["A", "B", "C"], "edges": [["A", "B"], ["B", "C"]]}
    result = b.grade(graph, gold)
    assert result["resource_recall"] == 2 / 3
    assert result["edge_precision"] == 1 and result["edge_recall"] == 0.5
    assert result["missing_nodes"] == 1


def test_reject_archive_traversal(tmp_path):
    archive = tmp_path / "archive.zip"
    with zipfile.ZipFile(archive, "w") as f:
        f.writestr("root/../outside.tf", "invalid")
    with pytest.raises(ValueError):
        b.unpack(archive, tmp_path, "")


def test_cache(tmp_path):
    case = b.MANIFEST["cases"][0]
    with pytest.raises(FileNotFoundError):
        b.download(case, tmp_path, True)
    (tmp_path / (b.MANIFEST["repos"][case["repo"]][1] + ".zip")).write_bytes(b"invalid")
    with pytest.raises(ValueError):
        b.download(case, tmp_path, True)


def test_stream_php_and_exclude_comment(tmp_path):
    source = tmp_path / "app.zip"
    case = {
        "id": "app",
        "php_files": 1,
        "checks": [["lib/file.php", "HTTP", 3]],
        "exclude": [["lib/file.php", "HTTP", 2]],
    }
    with zipfile.ZipFile(source, "w") as f:
        f.writestr("root/lib/file.php", "<?php\n/* curl_exec($ch); */\ncurl_exec($ch);")
        f.writestr("root/readme.txt", "ignored")
    g = b.php_graph(source, case)
    assert not b.probes(g, case, {})
    assert not (tmp_path / "lib").exists()
    with zipfile.ZipFile(source, "w") as f:
        f.writestr("root/../bad.php", "<?php")
    with pytest.raises(ValueError):
        b.php_graph(source, case)
