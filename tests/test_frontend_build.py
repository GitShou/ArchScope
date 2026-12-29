import subprocess

import pytest

from archscope.frontend import ensure_ui


def test_refresh_checkout_only(tmp_path, monkeypatch):
    dist = tmp_path / "src/archscope/static"
    frontend = tmp_path / "frontend"
    guide = tmp_path / "docs/ArchScope-Guide.html"
    guide.parent.mkdir()
    guide.write_text("first guide")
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
        (dist / guide.name).write_bytes(guide.read_bytes())
        css.touch()
        if (frontend / "cli.mjs").exists():
            (dist / "cliSnapshot.js").write_bytes((frontend / "cli.mjs").read_bytes())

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
    entry = frontend / "cli.mjs"
    entry.write_text("first")
    ensure_ui(dist)
    ensure_ui(dist)
    assert len(calls) == 5
    entry.write_text("second")
    ensure_ui(dist)
    cli = dist / "cliSnapshot.js"
    assert cli.read_text() == "second"
    cli.unlink()
    ensure_ui(dist)
    assert len(calls) == 7 and cli.read_text() == "second"

    for name in ("share_policy.json", "physical_relays.json"):
        shared = dist.parent / name
        before = len(calls)
        shared.write_text("{}")
        ensure_ui(dist)
        shared.write_text('{"updated":true}')
        ensure_ui(dist)
        ensure_ui(dist)
        assert len(calls) == before + 2

    before = len(calls)
    guide.write_text("updated guide")
    ensure_ui(dist)
    bundled = dist / guide.name
    assert bundled.read_bytes() == guide.read_bytes()
    bundled.write_text("stale")
    ensure_ui(dist)
    assert bundled.read_bytes() == guide.read_bytes()
    bundled.unlink()
    ensure_ui(dist)
    ensure_ui(dist)
    assert len(calls) == before + 3 and bundled.read_bytes() == guide.read_bytes()

    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "npm")

    monkeypatch.setattr(subprocess, "run", fail)
    source.write_text("newer")
    for _ in range(2):
        with pytest.raises(subprocess.CalledProcessError):
            ensure_ui(dist)
