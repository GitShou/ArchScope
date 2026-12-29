"""Compare a synthetic local tree with an in-memory archive. No Git process."""

import io
import json
from zipfile import ZipFile, ZipInfo

import pytest

from archscope import analysis_cache, app_inventory, git_source
from archscope.analysis import analyze_single
from archscope.input_files import OMISSIONS, SNAPSHOT_VERSION

SHA = "a" * 40


def trees(tmp_path, files):
    local = tmp_path / "local"
    snapshot = tmp_path / SNAPSHOT_VERSION / SHA
    snapshot.mkdir(parents=True)
    archive = io.BytesIO()
    with ZipFile(archive, "w") as z:
        for name, content in files.items():
            file = local / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content.encode())
            z.writestr(name, content)
    git_source.export(archive, snapshot)
    return local, snapshot


def test_same_extensions_and_exclusions(tmp_path):
    enabled = {
        "app/page.tsx": "export default function Page(){ return <p /> }",
        "app/button.jsx": "export const Button = () => <button/>",
        "app/util.mjs": "export const ok = 1",
        "app/util.cjs": "module.exports = {}",
        "app/util.test.js": "ignored",
        "app/Test.kt": "ignored",
        "nginx/base.conf": "server { location / { proxy_pass http://api:8080; } }",
        "app/Dockerfile.dev": "FROM node:22",
        "docker-compose.yml": "services: {api: {build: {context: app, dockerfile: Dockerfile.dev}}}",
        "yarn.lock": "",
        "terraform.tfvars": "count = 1",
    }
    ignored = {
        f"{folder}/unrelated.tsx": "ignored"
        for folder in (".aws", ".git", ".codex", ".next", ".yarn", "node_modules", "Dist", "build")
    }
    local, snapshot = trees(tmp_path, {**enabled, **ignored, ".env": "private"})
    assert {p.relative_to(snapshot).as_posix() for p in snapshot.rglob("*") if p.is_file()} == set(
        enabled
    )
    graph = analyze_single(local, {})
    other = analyze_single(snapshot, {})
    assert graph["_applications"] == other["_applications"]
    assert graph["nodes"] == other["nodes"] and graph["edges"] == other["edges"]
    assert any(e["kind"] == "COMPOSE_BUILD" for e in graph["edges"])
    report = graph["_applications"][0]["report"]
    assert {"Yarn", "nginx", "Docker Compose"} <= set(report["technologies"])
    assert {i["file"] for i in report["issues"]} == {"app/Test.kt", "app/util.test.js"}
    before = analysis_cache.fingerprint(snapshot, {}, False)
    for file in enabled:
        (snapshot / file).write_text("changed")
        after = analysis_cache.fingerprint(snapshot, {}, False)
        assert after and before != after
        before = after


def test_snapshot_reports_skips_without_reading_links_or_oversize_files(tmp_path, monkeypatch):
    monkeypatch.setattr(git_source, "MAX_FILE_BYTES", 20)
    snapshot = tmp_path / SNAPSHOT_VERSION / SHA
    snapshot.mkdir(parents=True)
    archive = io.BytesIO()
    with ZipFile(archive, "w") as z:
        z.writestr("ok.tsx", "const ok = 1")
        z.writestr("big.tsx", "PRIVATE_PAYLOAD" * 2)
        z.writestr(OMISSIONS, "FORGED")
        link = ZipInfo("alias.tsx")
        link.external_attr = 0o120777 << 16
        z.writestr(link, "PRIVATE_LINK_TARGET")
    git_source.export(archive, snapshot)
    assert not (snapshot / "big.tsx").exists() and not (snapshot / "alias.tsx").exists()
    marker = (snapshot / OMISSIONS).read_text()
    assert "PRIVATE" not in marker and "FORGED" not in marker
    graph = analyze_single(snapshot, {})
    assert graph["metadata"]["partial"]
    report = graph["_applications"][0]["report"]
    assert report["languages"][0]["excluded"] == 2
    assert {r["file"] for r in report["issues"]} == {"big.tsx", "alias.tsx"}
    first = analysis_cache.fingerprint(snapshot, {}, False)
    (snapshot / OMISSIONS).write_text(json.dumps({"files": {"../private.tsx": "size"}}))
    assert analysis_cache.fingerprint(snapshot, {}, False) != first
    assert "private.tsx" not in json.dumps(analyze_single(snapshot, {}))


@pytest.mark.parametrize("limit", ["_MAX_FILES", "_MAX_BYTES"])
def test_application_cap_preserves_the_same_partial_results(tmp_path, monkeypatch, limit):
    monkeypatch.setattr(app_inventory, limit, 1 if limit == "_MAX_FILES" else 12)
    reports = []
    for tree in trees(tmp_path, {"b.mjs": "const b = 2", "a.tsx": "const a = 1"}):
        graph = analyze_single(tree, {})
        assert graph["metadata"]["partial"]
        reports.append(graph["_applications"][0]["report"])
    assert reports[0] == reports[1]
    assert reports[0]["issues"][0]["file"] == "b.mjs"
    assert "上限" in reports[0]["issues"][0]["reason"]


def test_same_sha_is_exported_once_per_version_without_replacing_legacy(tmp_path, monkeypatch):
    legacy = tmp_path / SHA
    legacy.mkdir()
    (legacy / "old.js").write_text("old")
    (tmp_path / "mirror.git").mkdir()
    archives = []

    def mock_git(root, command, *args, out=None):
        if command == "rev-parse":
            return SHA
        if command == "archive":
            archives.append(SHA)
            with ZipFile(out, "w") as z:
                z.writestr("page.tsx", "export default () => <p/>")
        else:
            assert command == "fetch"

    monkeypatch.setattr(git_source, "run_git", mock_git)
    for _ in range(2):
        tree, sha = git_source._snapshot(tmp_path, tmp_path, "demo", "main", "", {})
        assert sha == SHA and tree != legacy and (tree / "page.tsx").is_file()
        assert (legacy / "old.js").read_text() == "old"
    assert archives == [SHA]
