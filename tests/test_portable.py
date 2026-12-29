"""Verify release contents without installing or executing a Windows binary."""

import json
from pathlib import Path

import pytest

from archscope.portable import APP, MANIFEST, REQUIRED, digest, verify


def sample(root: Path) -> Path:
    app = root / "展開した アプリ"
    files = {}
    for name in REQUIRED | {"notices/build-environment.txt", "はじめに.txt"}:
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
        files[name] = digest(path)
    (app / MANIFEST).write_text(json.dumps({"version": "0.1.2", "files": files}), "utf-8")
    return app


def test_portable_release_moves_without_reading_or_overwriting_user_data(tmp_path):
    root = sample(tmp_path)
    assert verify(root) == "0.1.2"
    assert not (root / "data").exists()
    (root / "data").mkdir()
    (root / "data/history.sqlite").write_bytes(b"local history")
    (root / "notes.txt").write_text("personal notes")
    moved = root.rename(tmp_path / "moved")
    assert verify(moved) == "0.1.2"
    assert (moved / "data/history.sqlite").read_bytes() == b"local history"


@pytest.mark.parametrize(
    "name", sorted(REQUIRED | {"はじめに.txt", "notices/build-environment.txt"})
)
def test_changed_or_missing_file(tmp_path, name):
    root = sample(tmp_path)
    path = root / name
    path.write_bytes(b"modified")
    with pytest.raises(ValueError):
        verify(root)
    path.unlink()
    with pytest.raises(ValueError):
        verify(root)


def test_mixed_runtime_rejected(tmp_path):
    root = sample(tmp_path)
    (root / "_internal/old.dll").write_bytes(b"obsolete")
    with pytest.raises(ValueError):
        verify(root)


@pytest.mark.parametrize("bad", [False, [], {}, {"version": "../1"}, {"version": "1", "files": 0}])
def test_invalid_manifest(tmp_path, bad):
    root = sample(tmp_path)
    (root / MANIFEST).write_text(json.dumps(bad), "utf-8")
    with pytest.raises(ValueError):
        verify(root)


@pytest.mark.parametrize("name", ["../outside", "C:/x", "data/history.sqlite", APP])
def test_manifest_only_describes_required_distribution_files(tmp_path, name):
    root = sample(tmp_path)
    path = root / MANIFEST
    manifest = json.loads(path.read_bytes())
    if name == APP:
        del manifest["files"][APP]
    else:
        manifest["files"][name] = "0" * 64
    path.write_text(json.dumps(manifest), "utf-8")
    with pytest.raises(ValueError):
        verify(root)


def test_windows_release_retention_and_checksums():
    releases = Path(__file__).resolve().parents[1] / "releases" / "windows"
    archives = list(releases.glob("*.zip"))
    assert 1 <= len(archives) <= 3, "Keep the latest Windows ZIP and at most two earlier releases"
    checksums = (releases / "SHA256SUMS.txt").read_text("ascii").splitlines()
    assert sorted(checksums) == sorted(f"{digest(path)}  {path.name}" for path in archives)
