"""Three independent local repositories, analyzed without builds or external clients."""

import json
import re
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import web
from archscope.analysis import analyze_single
from archscope.investigation_benchmark import score
from archscope.investigation_plan import expand_candidates
from archscope.investigation_sources import inspect_related
from archscope.providers import Adapter
from archscope.workspace import workspace

BACK = {
    "src/server.ts": """import express from 'express';
import {Pool} from 'pg';
import AWS from 'aws-sdk';
const app=express();
const pool=new Pool({connectionString:process.env.DATABASE_URL});
const s3=new AWS.S3();
app.get('/users/:id',async (req,res)=>{
 await s3.getObject({Bucket:process.env.BUCKET,Key:"X"}).promise();
 res.send(await pool.query("SELECT 1"));
});
app.listen(3000);""",
    "Dockerfile": 'FROM node\nWORKDIR /app\nCOPY . .\nCMD ["node","src/server.ts"]',
    "compose.yml": "services:\n  api:\n    image: demo:1\n    build: .\n    ports: ['8080:3000']\n",
    "nginx.conf": "server { location /api/ { proxy_pass http://api:3000/; } }",
    "openapi.yml": "openapi: 3.0.0\npaths:\n  /users/{id}:\n    get:\n      operationId: getUser\n",
}

FRONT = {
    "app/users/page.tsx": """import {UserList} from "../../components/UserList";
export default function Page(){return <UserList/>}""",
    "components/UserList.tsx": """import useSWR from "swr";
import {fetcher} from "../api";
export function UserList({id}){const x=useSWR(`/api/users/${id}?secret=sample-only`,fetcher);return <div/>}""",
    "api.ts": "export const fetcher=(url:string)=>fetch(url).then(x=>x.json());",
    "package.json": '{"dependencies":{"next":"16","react":"19","@mui/material":"7","swr":"2"}}',
    "demo.test.ts": "throw 1",
    "extra.java": "ignored",
}
INFRA = {
    "main.yml": """Resources:
  Task:
    Type: AWS::ECS::TaskDefinition
    Properties:
      ContainerDefinitions:
        - Name: app
          Image: demo:1
          Environment:
            - Name: BUCKET
              Value: !Ref Store
  Store:
    Type: AWS::S3::Bucket
  Database:
    Type: AWS::RDS::DBInstance
    Properties:
      Engine: postgres
"""
}


def setup_files(base, **repos):
    roots = {}
    for repo, files in repos.items():
        for file, source in files.items():
            path = base / repo / file
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(source, encoding="utf8")
    graph = workspace(
        base,
        {"project": "example", "repositories": [{"id": s, "path": s} for s in repos]},
        analyze_single,
        True,
        source_map=roots,
    )
    return graph, roots


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("AWS")))


def test_flow_across_projects(tmp_path):
    graph, roots = setup_files(tmp_path, front=FRONT, back=BACK, infra=INFRA)
    app = graph["application"]
    assert {"Docker", "SWR", "Express", "nginx", "PostgreSQL", "Next.js", "MUI"} <= set(
        app["technologies"]
    )
    report = next(x for x in app["repositories"] if x["id"] == "front")
    stats = {x["language"]: x for x in report["languages"]}
    assert stats["Java"]["unsupported"] == stats["TypeScript"]["excluded"] == 1
    assert stats["TSX"]["analyzed"] == 2
    (flow,) = app["flows"]
    assert flow["status"] == "matched" and flow["path"] == "/users/:id"
    labels = [s["label"] for s in flow["steps"]]
    assert "nginx → api:3000/users/:param" in labels
    assert "fetch ・ GET /api/users/:param" in labels
    assert "Docker ・ 待受 3000 ・ 公開 8080" in labels
    assert labels[-3:] == ["S3 GetObject", "Store", "PostgreSQL SELECT"]
    for s in flow["steps"]:
        assert s["node"] in graph["nodes"]
        assert (
            1
            <= s["line"]
            <= len((roots[s["repository"]] / s["file"]).read_text(encoding="utf8").splitlines())
        )
    assert flow["steps"][-1]["status"] == "unresolved"
    assert not any(
        v in str(graph)
        for v in [
            "BUCKET",
            "DATABASE_URL",
            "sample-only",
            "SELECT 1",
            "_applications",
            "_app_hints",
            "demo:1",
        ]
    )


@pytest.mark.parametrize(
    "url,linked",
    [
        ("http://localhost:8080/users/2", True),
        ("http://localhost:3000/users/2", False),
        ("http://api:3000/users/2", True),
        ("http://api:8080/users/2", False),
        ("http://localhost/users/2", False),
        ("http://other:3000/users/2", False),
    ],
)
def test_container_port_boundaries(tmp_path, url, linked):
    back = BACK.copy()
    if url == "http://localhost/users/2":
        back["compose.yml"] = back["compose.yml"].replace("8080:3000", "3000")
    graph, _ = setup_files(tmp_path, front={"page.tsx": f"fetch('{url}')"}, api=back)
    flow = graph["application"]["flows"][0]
    assert any(s["kind"] == "route" for s in flow["steps"]) is linked


def test_ambiguous_api_and_unknown_route(tmp_path):
    server = {
        "server.js": "const express=require('express');const app=express();app.get('/users/:id',fn);"
    }
    graph, _ = setup_files(
        tmp_path, one=server, two=server, ui={"page.js": "fetch('/users/8');fetch(dynamicURL);"}
    )
    flows = graph["application"]["flows"]
    ambiguous = next(f for f in flows if f["status"] == "ambiguous")
    assert len(set(ambiguous["steps"][-1]["candidates"])) == 2
    assert any(f["status"] == "unresolved" for f in flows)
    assert all(e["kind"] != "APP_REQUEST" for e in graph["edges"])


@pytest.mark.parametrize(
    "value,engine,duplicate,linked",
    [
        ("!GetAtt Database.Endpoint.Address", "postgres", False, True),
        ("!GetAtt Database.Endpoint.Port", "postgres", False, False),
        ("!Ref Database", "postgres", False, False),
        ("!GetAtt Database.Endpoint.Address", "mysql", False, False),
        ("!GetAtt Database.Endpoint.Address", "postgres", True, False),
    ],
)
def test_database_endpoint(tmp_path, value, engine, duplicate, linked):
    stack = (
        INFRA["main.yml"]
        .replace("BUCKET", "DATABASE_URL")
        .replace("!Ref Store", value)
        .replace("postgres", engine)
    )
    if duplicate:
        stack = stack.replace(
            "  Store:", "        - Name: worker\n          Image: demo:1\n  Store:"
        )
    graph, _ = setup_files(tmp_path, back=BACK, infra={"stack.yml": stack})
    step = graph["application"]["flows"][0]["steps"][-1]
    assert (step["label"] == "Database") is linked
    if engine == "mysql":
        assert not step.get("candidates")


def test_unsupported_and_unconnected(tmp_path):
    graph, _ = setup_files(
        tmp_path,
        ui={
            "a.tsx": "export const F = ()=> <div/>",
            "b.kt": "x",
            "bad.tsx": "const x = (",
            "hello.spec.ts": "1",
        },
    )
    report = graph["application"]["repositories"][0]
    assert len(report["issues"]) == 3 and report["no_connections"] == 1
    assert not graph["application"]["flows"]
    assert graph["metadata"]["partial"]


def test_investigation_rechecks_config_and_scopes_shared_calls(tmp_path):
    extra = {**FRONT, "app/other/page.tsx": FRONT["app/users/page.tsx"]}
    graph, roots = setup_files(tmp_path, front=extra, back=BACK, infra=INFRA)
    assert not graph["candidates"]
    expand_candidates(graph, roots, False)
    a, b = graph["candidates"]
    assert a["reference"] != b["reference"]
    assert inspect_related(roots, a)["cross_repository"]
    (roots["back"] / "compose.yml").write_text("")
    with pytest.raises(ValueError):
        inspect_related(roots, a)


def test_history_ai_baseline_and_rejection(tmp_path, monkeypatch):
    prompts = []

    def answer(self, **kwargs):
        raw = kwargs["messages"][0]["content"][0]["text"]
        prompts.append(raw)
        payload = json.loads(raw.rsplit("\n", 1)[1])
        value = {
            "action": next(iter(payload["available"]), "stop"),
            "proposals": payload["eligible"][:1] if not payload["available"] else [],
        }
        return {"output": {"message": {"content": [{"text": json.dumps(value)}]}}}

    monkeypatch.setattr(Adapter, "converse", answer)
    setup_files(
        tmp_path, infra=INFRA, front={"unused.ts": "const a = 1"}, back={"unused.ts": "const b = 2"}
    )
    config = tmp_path / "test.json"
    config.write_text(
        json.dumps({"repositories": [{"id": k, "path": k} for k in ("infra", "front", "back")]})
    )
    app = web.create_app(
        tmp_path, config, tmp_path / "db.sqlite", 8765, tmp_path, deployment="personal"
    )
    with TestClient(app, base_url="http://127.0.0.1:8765") as api:
        api.headers.update(
            {"X-Archscope": re.search('name="session" content="(.*?)"', api.get("/").text)[1]}
        )
        assert api.post("/api/runs").is_success
        setup_files(
            tmp_path, front={**FRONT, "app/other/page.tsx": FRONT["app/users/page.tsx"]}, back=BACK
        )
        assert api.post("/api/runs").is_success
        static = api.get("/api/runs/2").json()
        delta = static["application"]["changes"]
        assert delta["previous"] == 1 and delta["added"] and not delta["removed"]
        assert not prompts
        opts = {"ai": True, "provider": "mock", "investigation": True, "rounds": 5}
        preview = api.post("/api/preview", json=opts).json()
        assert len(preview["investigation"]["plan"]) == 2
        assert api.post(
            "/api/runs", json={**opts, "preview_digest": preview["preview_digest"]}
        ).is_success
        data = api.get("/api/runs/3").json()
        assert data["investigation"]["reason"] == "complete"
        assert len(prompts) == 3
        for private in [
            "BUCKET",
            "DATABASE_URL",
            "server.ts",
            "/users",
            "main.yml",
            "Task",
            "Store",
            "front/",
            "api:3000",
            "sample-only",
            "SELECT",
            "PostgreSQL",
            "compose.yml",
            "UserList",
            "source_digest",
        ]:
            assert private not in str(prompts)
        assert data["edges"] == static["edges"] and not data["application"]["changes"]["added"]
        assert len(data["inferred"]) == 1
        gold = {"positive": [["Store"], ["Database"]], "negative": [["Other"]]}

        def destinations(record):
            return {
                (s["label"],)
                for f in record["application"]["flows"]
                for s in f["steps"]
                if s["kind"] == "infrastructure" and s["label"] != "Task"
            }

        assert score(destinations(static), gold)["recall"] == 0.5
        assert score(destinations(data), gold)["recall"] == 1
        assert (
            sum(s["status"] == "inferred" for f in data["application"]["flows"] for s in f["steps"])
            == 1
        )
        assert api.put("/api/runs/3/review/0", json={"decision": "rejected"}).is_success
        assert destinations(api.get("/api/runs/3").json()) == destinations(static)
        for repo in ("front", "back"):
            for file in (tmp_path / repo).rglob("*"):
                if file.is_file():
                    file.write_text("")
        assert api.post("/api/runs").is_success
        delta = api.get("/api/runs/4").json()["application"]["changes"]
        assert delta["previous"] == 3 and delta["removed"]


def test_sibling_functions_have_the_same_parent_after_deployment_steps(tmp_path):
    code = (
        BACK["src/server.ts"]
        .replace(
            "app.get(",
            "async function first(){await pool.query('SELECT 2')}\nfunction second(){}\napp.get(",
        )
        .replace(" res.send", " first(); second(); res.send")
    )
    graph, _ = setup_files(tmp_path, front=FRONT, back={**BACK, "src/server.ts": code}, infra=INFRA)
    steps = graph["application"]["flows"][0]["steps"]
    first, second = [s for s in steps if s["label"] in {"first", "second"}]
    assert first["caller"] == second["caller"]
    assert steps[first["caller"]]["kind"] == "handler"
    db1, db2 = [s for s in steps if s["kind"] == "database"]
    assert steps[db1["caller"]] == first and db2["caller"] == first["caller"]
    assert not any(
        e["source_id"] == first["node"] and e["target_id"] == second["node"] for e in graph["edges"]
    )


def test_possible_literal_route_does_not_resolve_unknown_segment(tmp_path):
    back = {
        "app.js": """const express=require('express');const app=express();
app.get('/users/me',fn);app.get('/users/:id',fn);"""
    }
    graph, _ = setup_files(tmp_path, web={"route.js": "fetch(`/users/${id}`)"}, back=back)
    flow = graph["application"]["flows"][0]
    assert flow["status"] == "ambiguous" and len(flow["steps"][-1]["candidates"]) == 2
    assert all(e["kind"] != "APP_REQUEST" for e in graph["edges"])


def test_docker_with_unresolved_launch_cannot_use_repository_name(tmp_path):
    compose = BACK["compose.yml"] + "    volumes: ['./other:/app']\n"
    graph, _ = setup_files(tmp_path, front=FRONT, api={**BACK, "compose.yml": compose})
    assert not any(e["kind"] == "APP_ROUTE" for e in graph["edges"])


def test_invalid_spec_is_not_counted_as_success(tmp_path):
    graph, _ = setup_files(
        tmp_path, front=FRONT, back={**BACK, "openapi.yml": "openapi: 3.0.0\npaths: [\n"}
    )
    assert graph["metadata"]["partial"]
    assert any(
        issue["file"] == "openapi.yml"
        for repo in graph["application"]["repositories"]
        for issue in repo["issues"]
    )


def test_two_branches_on_one_line_keep_separate_ai_proposals(tmp_path):
    from archscope.history import _application_inferences
    from archscope.investigation_plan import add_inference

    code = """const express = require("express"), AWS = require("aws-sdk");
const app=express();const s3=new AWS.S3();
app.get('/users/:id',(req,res)=>{
 if(req.x)s3.getObject({Bucket:process.env.X});else s3.getObject({Bucket:process.env.Y});
});"""
    infra = {
        "infra.yml": "Resources:\n  A:\n    Type: AWS::S3::Bucket\n  B:\n    Type: AWS::S3::Bucket\n"
    }
    graph, roots = setup_files(tmp_path, back={"api.js": code}, infra=infra)
    expand_candidates(graph, roots, False)
    assert len(graph["candidates"]) == 4
    graph["inferred"] = []
    row = graph["candidates"][0]
    add_inference(graph, row, "e0", inspect_related(roots, row), "mock", 1)
    _application_inferences(graph)
    steps = graph["application"]["flows"][0]["steps"]
    assert [step["kind"] for step in steps[-3:]] == ["sdk", "infrastructure", "sdk"]
    assert steps[-2]["status"] == "inferred"
    assert steps[-1]["status"] == "unresolved"
    assert steps[steps[-1]["caller"]]["kind"] == "handler"
