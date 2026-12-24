"""Offline source fixtures. Never start the scripts, containers or services being inspected."""

import json

import pytest

from archscope.app_deployment import analyze, forward, startup_images
from archscope.integration_sources import token


def test_nginx_prefix_replacement_and_longest_match():
    files = {
        "proxy/nginx.conf": """
http {
  upstream pool {
    server api:3000;
  }
  server {
    # location /api/ { proxy_pass http://wrong; }
    location / { proxy_pass http://frontend; }
    location /api/ {
      proxy_pass http://pool/v2/;
    }
    location = /api/health { proxy_pass https://checks; }
    location /api/static/ { root /assets; }
  }
}
"""
    }
    rules = analyze(files)["proxies"]
    (hit,) = forward(rules, "/api/orders/:id?key=SECRET")
    assert (hit["host"], hit["port"], hit["path"]) == ("api", 3000, "/v2/orders/:id")
    assert hit["file"] == "proxy/nginx.conf" and hit["line"] == 10
    assert {s["line"] for s in hit["sites"]} >= {4, 9, 10}
    (health,) = forward(rules, "/api/health")
    assert (health["host"], health["port"], health["path"]) == ("checks", 443, "/api/health")
    (static,) = forward(rules, "/api/static/image")
    assert static["reason"] and static["path"] is None
    assert forward(rules, "/api/users/[id]")[0]["path"] == "/v2/users/[id]"
    assert forward(rules, "/login")[0]["host"] == "frontend"
    assert "SECRET" not in json.dumps(hit)


@pytest.mark.parametrize(
    "uri, expected",
    [
        ("http://api:3000", "/api/users"),
        ("http://api:3000/", "/users"),
        ("http://api:3000/backend", "/backendusers"),
        ("http://api:3000/new/", "/new/users"),
    ],
)
def test_proxy_preserves_or_replaces_uri_exactly(uri, expected):
    rules = analyze({"routes.conf": f"location /api/ {{ proxy_pass {uri}; }}"})["proxies"]
    assert forward(rules, "/api/users")[0]["path"] == expected
    assert not forward(rules, "/other")


def test_rewrite_and_unresolved_directives_never_leak_values():
    rules = analyze(
        {
            "nginx.conf": """
    server {
        location /v1/ { rewrite ^/v1/(.*)$ /new/$1 break; proxy_pass http://backend:81; }
        location /a/ { proxy_pass http://user:SECRET@backend/sensitive; }
        location /b/ { proxy_pass http://$SECRET:81/internal; }
        location /c/ { proxy_pass http://backend:$SECRET; }
        location /d/ { proxy_pass http://backend$request_uri; }
        location /e/ { rewrite (.*) /SECRET last; proxy_pass http://backend:81; }
    }
    """
        }
    )["proxies"]
    assert forward(rules, "/v1/users")[0]["path"] == "/new/users"
    for key in "abcde":
        (hit,) = forward(rules, f"/{key}/users")
        assert hit["reason"] and not hit["path"]
    assert "SECRET" not in json.dumps(rules)


def test_duplicate_and_sensitive_locations_stay_unresolved():
    marker = "A" * 32
    rules = analyze(
        {
            "nginx.conf": f"""
        location /api/ {{ proxy_pass http://first; }}
        location /api/ {{ proxy_pass http://second; }}
        location /other/ {{ proxy_pass http://third/{marker}/; }}
    """
        }
    )["proxies"]
    assert marker not in json.dumps(rules)
    for path in ("/api/users", "/other/routes"):
        (hit,) = forward(rules, path)
        assert hit["reason"] and not hit["path"] and not hit["host"]


def test_server_return_preempts_location():
    rules = analyze(
        {"nginx.conf": "server { return 403; location /api/ { proxy_pass http://api:8080/; } }"}
    )["proxies"]
    (hit,) = forward(rules, "/api/users")
    assert hit["reason"] and not hit["path"] and not hit["host"]
    static = analyze({"nginx.conf": "server { location /api/ { root /assets; } }"})["proxies"]
    assert forward(static, "/api/users")[0]["reason"]


def test_final_stage_package_script_and_compose_port_mapping():
    files = {
        "services/api/Dockerfile": """FROM node AS build
CMD ["node","other.js"]
EXPOSE 9000
FROM node:22-alpine
WORKDIR /app
COPY . .
ENTRYPOINT ["npm"]
CMD ["run", "serve"]
""",
        "services/api/package.json": json.dumps(
            {"scripts": {"serve": "node src/server.js", "dev": "node other.js"}}
        ),
        "services/api/src/server.js": """
const express = require('express');
const app = express();
app.listen(process.env.PORT || 3001);
""",
        "services/api/other.js": "console.log('wrong stage')",
        "compose.yaml": """
services:
  api:
    build: ./services/api
    image: registry.test/orders:prod
    environment: {PORT: 3000, PASSWORD: SECRET}
    ports: ["127.0.0.1:8080:3000"]
""",
    }
    data = analyze(files)
    (container,) = data["containers"]
    assert container["line"] == 4 and container["entry"] == "services/api/src/server.js"
    assert container["service"] == "api" and container["image_hash"] == token(
        "registry.test/orders:prod"
    )
    assert (container["port"], container["target"], container["published"]) == (3000, 3000, 8080)
    assert {s["file"] for s in container["sites"]} >= set(files) - {"services/api/other.js"}
    assert "SECRET" not in json.dumps(data) and "registry.test" not in json.dumps(data)


def test_startup_images_only_from_running_containers():
    script = """# docker run ignored:dev
docker pull only:pull
docker run -d -p 8080:3000 --name web -e KEY=SECRET registry.test/shop:prod
sudo docker run --rm registry.test/cache:prod arg
echo docker run ignored:debug
docker run -d $DYNAMIC
"""
    assert startup_images(script, 30) == {
        token("registry.test/shop:prod"): 32,
        token("registry.test/cache:prod"): 33,
    }


def test_compose_command_overrides_and_environment_fallback():
    files = {
        "Dockerfile": """FROM node AS build
WORKDIR /app
COPY . .
FROM build AS live
ENV WEB_PORT=7000
CMD ["node", "old.js"]
""",
        "src/server.js": 'const express = require("express"); const app=express(); app.listen(process.env.WEB_PORT || 3333);',
        "old.js": 'const express = require("express"); const app=express(); app.listen(3333);',
        "docker-compose.yaml": """
services:
  web:
    build: .
    command: ["node", "src/server.js"]
    ports:
      - target: 7000
        published: "8000"
  debug:
    build: .
    entrypoint: node src/server.js
    environment: [WEB_PORT=9000]
    ports: ["8888:9000/tcp", "8401:8400/udp"]
  dynamic:
    build: .
    command: node src/server.js
    environment: [WEB_PORT=$UNRESOLVED]
    ports: ["9999:7000"]
""",
    }
    entries = {r["service"]: r for r in analyze(files)["containers"]}
    assert set(entries) == {"web", "debug", "dynamic"}
    for name, port, host in (("web", 7000, 8000), ("debug", 9000, 8888)):
        item = entries[name]
        assert item["entry"] == "src/server.js" and item["line"] == 4
        assert (item["port"], item["target"], item["published"]) == (port, port, host)
    assert entries["dynamic"]["port"] is None and entries["dynamic"]["reason"]


def test_copy_from_stage_follows_only_the_source_in_the_build_context():
    files = {
        "backend/Dockerfile": """FROM node AS build
WORKDIR /build
COPY . .
FROM node
WORKDIR /run
COPY --from=build /build/src ./lib
ENTRYPOINT ["node"]
CMD ["lib/app.js"]
""",
        "backend/src/app.js": 'const e=require("express"); const app=e(); app.listen(7001);',
        "backend/lib/app.js": 'const e=require("express"); const app=e(); app.listen(5000);',
        "deploy.sh": "docker build -t api:release ./backend",
    }
    (item,) = analyze(files)["containers"]
    assert (item["entry"], item["port"]) == ("backend/src/app.js", 7001)
    assert item["image_hash"] == token("api:release")
    assert {"file": "deploy.sh", "line": 1} in item["sites"]


def test_compose_path_and_env_overrides_do_not_use_shadowed_docker_values():
    files = {
        "Dockerfile": "FROM node\nWORKDIR /app\nCOPY . .\nENV PORT=8080\nCMD node app.js",
        "app.js": 'const e=require("express"); const app=e(); app.listen(process.env.PORT||3000);',
        "v2/app.js": 'const e=require("express"); const app=e(); app.listen(9000);',
        "compose.yml": """services:
  moved: {build: ., working_dir: /app/v2}
  masked: {build: ., volumes: ["./v2:/app"]}
  masked_file: {build: ., volumes: [{type: bind, source: ./v2/app.js, target: /app/app.js}]}
  other: {build: ., volumes: ["./logs:/logs:ro"]}
  external: {build: ., env_file: .env}
  explicit: {build: ., env_file: .env, environment: {PORT: 5500}}
""",
    }
    entries = {r["service"]: r for r in analyze(files)["containers"]}
    assert entries["moved"]["entry"] == "v2/app.js" and entries["moved"]["port"] == 9000
    assert not entries["masked"]["entry"] and not entries["masked_file"]["entry"]
    assert entries["other"]["port"] == 8080
    assert entries["external"]["port"] is None and entries["external"]["reason"]
    assert entries["explicit"]["port"] == 5500


def test_mismatched_port_or_dynamic_command_is_unresolved():
    files = {
        "Dockerfile": "FROM node\nCMD node index.js",
        "index.js": 'const express=require("express"); const app=express(); app.listen(3000);',
        "compose.yaml": "services:\n  api:\n    build: .\n    ports: ['3000:8080']\n",
    }
    (item,) = analyze(files)["containers"]
    assert item["reason"] and item["target"] == 8080 and item["port"] == 3000
    files["Dockerfile"] = "FROM node\nEXPOSE 3000\nCMD node $PRIVATE_SCRIPT"
    (item,) = analyze(files)["containers"]
    assert item["reason"] and item["entry"] is None and item["port"] is None
    assert "PRIVATE_SCRIPT" not in json.dumps(item)


def test_isolate_invalid_input_and_non_unique_upstream():
    data = analyze(
        {
            "Dockerfile": "FROM node\nCMD [",
            "compose.yaml": "services: [",
            "bad.conf": "server { location / { proxy_pass http://broken;",
            "good.conf": "upstream web { server a; server b; } server { location / { proxy_pass http://web; } }",
        },
        listeners=[],
    )
    assert data["errors"] == ["Dockerfile", "bad.conf", "compose.yaml"]
    assert data["containers"][0]["reason"]
    (rule,) = forward(data["proxies"], "/orders")
    assert rule["reason"] and rule["host"] is None


def test_runtime_scripts_and_heredoc_are_never_treated_as_build_evidence():
    assert startup_images("cat <<EOF\ndocker run ignored:prod\nEOF", 20) == {}
    data = analyze(
        {
            "Dockerfile": "FROM node\nCMD npm start",
            "package.json": json.dumps({"scripts": {"start": "npm run start"}}),
            "docker-compose.yml": "services:\n  api:\n    build: .\n    image: user:SECRET@host/demo",
        },
        listeners=[],
    )
    (item,) = data["containers"]
    assert item["entry"] is None and item["image_hash"] is None
    assert item["reason"] and "SECRET" not in json.dumps(data)
