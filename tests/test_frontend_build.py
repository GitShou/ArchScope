import subprocess

import pytest

from archscope.frontend import ensure_ui


def test_refresh_checkout_only(tmp_path, monkeypatch):
    dist = tmp_path / "src/archscope/static"
    frontend = tmp_path / "frontend"
    (frontend / "src").mkdir(parents=True)
    for name in ("package.json", "package-lock.json", "tsconfig.json"):
        (frontend / name).write_text("{}")
    source = frontend / "src/projects.tsx"
    source.write_text("GitLab")
    dist.mkdir(parents=True)
    bundle = dist / "app.js"
    bundle.write_text("old UI")
    css = dist / "app.css"
    css.touch()
    calls = []

    def build(cmd, *, cwd, check):
        assert cwd == frontend and cmd[1:] == ["run", "build"] and check
        calls.append(cmd)
        bundle.write_bytes(source.read_bytes())
        css.touch()

    monkeypatch.setattr(subprocess, "run", build)
    ensure_ui(dist)
    assert bundle.read_text() == "GitLab"
    ensure_ui(dist)
    assert len(calls) == 1
    bundle.write_text("old UI")
    ensure_ui(dist)
    assert bundle.read_text() == "GitLab"
    css.unlink()
    ensure_ui(dist)
    source.write_text("updated")
    ensure_ui(dist)
    assert bundle.read_text() == "updated"
    ensure_ui(tmp_path / "site-packages/archscope/static")
    assert len(calls) == 4

    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "npm")

    monkeypatch.setattr(subprocess, "run", fail)
    source.write_text("newer")
    for _ in range(2):
        with pytest.raises(subprocess.CalledProcessError):
            ensure_ui(dist)
