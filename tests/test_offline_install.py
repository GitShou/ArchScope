"""Exercise local setup, atomic release selection and rollback without running an EXE."""

import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from archscope import offline_install as setup


def package(tmp_path, version="1.0", extra=None):
    dist = tmp_path / version
    dist.mkdir()
    files = {
        setup.APP: b"placeholder",
        "_internal/archscope/static/app.js": version.encode(),
        **(extra or {}),
    }
    exe = dist / "ArchScopeSetup.exe"
    exe.write_bytes(version.encode())
    payload = dist / "payload.zip"
    with ZipFile(payload, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        manifest = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
        archive.writestr("manifest.json", json.dumps({"version": version, "files": manifest}))
    return exe, version, setup.digest(payload)


def test_upgrade_and_rollback_preserve_workspace_and_mcp_choice(tmp_path, monkeypatch):
    base = tmp_path / "folder with spaces" / "ArchScope"
    v1 = package(tmp_path)
    first = setup.install(base, *v1, None)
    assert not (base / setup.MCP).exists()
    assert setup.launch(base, ["--verify"], False) == 0
    with pytest.raises(ValueError):
        setup.launch(base, [], True)
    v2 = package(tmp_path, "2.0")
    current = setup.install(base, *v2, True)
    assert current != first
    assert (base / setup.LAUNCHER).read_bytes() == b"2.0"
    assert (base / setup.MCP).is_file()
    assert (base / "versions" / first / setup.APP).is_file()
    assert setup.install(base, *v2, None) == current
    runner = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    monkeypatch.setattr(subprocess, "run", runner)
    assert setup.launch(base, ["--port", "9123"], False) == 0
    assert runner.call_args.kwargs["cwd"] == base
    assert runner.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert setup.launch(base, ["--port", "9123"], True) == 0
    assert Path(runner.call_args.args[0][0]).name == setup.AGENT
    assert setup.rollback(base) == first
    with pytest.raises(ValueError):
        setup.launch(base, [], True)
    assert setup.rollback(base) == current
    assert setup.install(base, *v2, False) != current
    with pytest.raises(ValueError):
        setup.launch(base, [], True)


@pytest.mark.parametrize(
    "bad",
    [
        "../parent",
        "/absolute",
        r"C:\drive",
        "X:ads",
        "a/b:ads",
        "a//b",
        "CON",
        "foo.txt.",
        "NUL.txt",
        r"..\escape",
        "ARCHSCOPEAPP.EXE",
        "x/NUL/file",
    ],
)
def test_bad_archive_names_do_not_escape_or_replace(tmp_path, bad):
    root = tmp_path / "install"
    first = setup.install(root, *package(tmp_path), False)
    update = package(tmp_path, "2.0", {bad: b"new"})
    with pytest.raises(ValueError):
        setup.install(root, *update, False)
    assert setup.read_state(root)["current"]["release"] == first
    assert setup.launch(root, ["--verify"], False) == 0
    assert not (root / "versions" / "parent").exists()


def test_modified_payload_and_release_rejected(tmp_path):
    root = tmp_path / "install"
    original = package(tmp_path)
    release = setup.install(root, *original, None)
    current = root / "versions" / release
    file = current / setup.APP
    file.write_bytes(b"modified")
    with pytest.raises(ValueError):
        setup.launch(root, ["--verify"], False)
    (original[0].parent / "payload.zip").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        setup.install(root, *original, None)
    assert setup.read_state(root)["current"]["release"] == release


def test_crash_before_activation_leaves_current_usable(tmp_path, monkeypatch):
    base = tmp_path / "offline"
    first = setup.install(base, *package(tmp_path), True)
    update = package(tmp_path, "2.0")
    with monkeypatch.context() as patch:
        patch.setattr(setup, "write_state", Mock(side_effect=InterruptedError()))
        with pytest.raises(InterruptedError):
            setup.install(base, *update, None)
    assert setup.read_state(base)["current"]["release"] == first
    assert setup.launch(base, ["--verify"], False) == 0
    assert setup.install(base, *update, None) != first
    assert setup.read_state(base)["current"]["mcp"] is True


def test_nonempty_directory_is_not_taken_over(tmp_path):
    root = tmp_path / "shared"
    root.mkdir()
    target = root / "ArchScope.exe"
    target.write_bytes(b"unrelated")
    with pytest.raises(ValueError):
        setup.install(root, *package(tmp_path), False)
    assert target.read_bytes() == b"unrelated"
    assert not (root / setup.STATE).exists()


def test_invalid_rollback_target_remains_inactive(tmp_path):
    root = tmp_path / "install"
    first = setup.install(root, *package(tmp_path), False)
    current = setup.install(root, *package(tmp_path, "2.0"), False)
    (root / "versions" / first / "old.bin").write_bytes(b"modified")
    with pytest.raises(ValueError):
        setup.rollback(root)
    assert setup.read_state(root)["current"]["release"] == current
