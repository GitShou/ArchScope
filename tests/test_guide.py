"""The offline user guide is one fixed UI asset, independent of the analysis input."""

import base64
import hashlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from archscope.web import create_app

GUIDE = Path(__file__).parents[1] / "docs/ArchScope-Guide.html"
ORIGIN = "http://127.0.0.1:8765"


@pytest.mark.parametrize("launcher", [True, False])
def test_guide_routes_and_policy(tmp_path, launcher):
    dist = tmp_path / "static"
    dist.mkdir()
    asset = dist / GUIDE.name
    repo = tmp_path / "project"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / GUIDE.name).write_text("analysis input")
    app = create_app(repo, None, tmp_path / "db.sqlite", 8765, dist, launcher=launcher)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/guide.html").status_code == 404
        asset.touch()
        assert client.get("/guide.html").status_code == 404
        asset.write_bytes(GUIDE.read_bytes())
        reply = client.get("/guide.html")
        assert reply.status_code == 200 and reply.content == GUIDE.read_bytes()
        assert reply.headers["content-type"].startswith("text/html")
        assert "attachment" not in reply.headers.get("content-disposition", "")
        assert reply.headers["cache-control"] == "no-store"
        assert reply.headers["referrer-policy"] == "no-referrer"
        # The HTML parser normalizes CRLF before checking the inline script.
        scripts = re.findall(r"<script>(.*?)</script>", GUIDE.read_text("utf8"), re.DOTALL)
        assert len(scripts) == 1
        digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
        csp = reply.headers["content-security-policy"]
        assert f"script-src 'sha256-{digest}';" in csp
        assert "connect-src 'none'" in csp and "frame-ancestors 'none'" in csp
        assert "default-src 'self'" in client.get("/").headers["content-security-policy"]
        assert client.get("/api/runs").status_code == 403
        for headers in ({"host": "invalid"}, {"origin": "https://example.org"}):
            assert client.get("/guide.html", headers=headers).status_code == 403
        assert client.get("/guide.html/other").status_code == 404
        assert client.get("/docs/ArchScope-Guide.html").status_code == 404
