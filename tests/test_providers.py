import json
import re
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import codex_cli, providers
from archscope.cli import main
from archscope.cloud import Options, execute, preview
from archscope.web import create_app

SECRET = "PRIVATE_VALUE_NOT_FOR_UPLOAD"
CANDIDATE = {"operation": "PutItem", "from": "private-node", "to": "other-node"}
API = {
    "ai": True,
    "provider": "openai",
    "openai_model": "demo",
    "budget_usd": "1",
    "input_rate": "1",
    "output_rate": "3",
}


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.delenv("ARCHSCOPE_ENVIRONMENT", raising=False)
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("AWS")))
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(side_effect=AssertionError("OpenAI")))
    monkeypatch.setattr("subprocess.Popen", Mock(side_effect=AssertionError("CLI")))
    (tmp_path / "app.py").write_text(f"def handler(): unknown.put_item(Item='{SECRET}')")
    (tmp_path / "app.yaml").write_text("""Resources:
  Data:
    Type: AWS::DynamoDB::Table
  Api:
    Type: AWS::Lambda::Function
    Properties:
      Handler: app.handler
      Environment:
        Variables:
          TABLE_NAME: !Ref Data
""")


def client(base, env="company"):
    ui = TestClient(
        create_app(base, None, base / "db.sqlite", 8765, base, deployment=env),
        base_url="http://127.0.0.1:8765",
    )
    ui.headers.update(
        {"x-archscope": re.search('name="session" content="(.*?)"', ui.get("/").text)[1]}
    )
    return ui


@pytest.mark.parametrize("endpoint", ["preview", "provider-check", "runs"])
def test_policy(tmp_path, endpoint):
    ui = client(tmp_path)
    assert ui.get("/api/defaults").json()["providers"] == ["bedrock", "mock"]
    for p in [
        API,
        {"ai": True, "provider": "codex"},
        {"environment": "personal"},
        {"api_key": "example"},
    ]:
        assert ui.post("/api/" + endpoint, json=p).status_code == 422
    assert not ui.get("/api/runs").json()["runs"]


def test_env_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHSCOPE_ENVIRONMENT", "company")
    with pytest.raises(ValueError):
        client(tmp_path, "personal")
    assert (
        main(["generate", "--repo", str(tmp_path), "--environment", "personal", "--ai", "assist"])
        == 2
    )


def test_stack_sources_use_the_preview_analysis(tmp_path):
    ui = client(tmp_path)
    initial = ui.post("/api/preview", json={}).json()
    (key,) = initial["stacks"]
    assert initial["stack_sources"] == {key: {"file": "app.yaml"}}
    assert ui.post("/api/runs", json={"cfn_inputs": {key: {"stack_name": "Old"}}}).is_success
    response = ui.post(
        "/api/preview",
        json={
            "cfn_inputs": {key: {"stack_name": "Current", "account_id": "123456789012"}},
            "stacks": {key: "Verification-Only"},
        },
    ).json()
    assert response["stacks"] == [key]
    assert response["stack_sources"] == {key: {"file": "app.yaml", "stack_name": "Current"}}
    assert "Verification-Only" not in json.dumps(response)
    assert "123456789012" not in json.dumps(response)
    assert ui.get("/api/runs/1").json()["cfn"][key]["stack_name"] == "Old"


def test_stack_sources_only_include_target_templates():
    child = "one/Network/Database"
    data = {
        "metadata": {},
        "diagnostics": [],
        "nodes": {
            "db": {"type": "AWS::RDS::DBInstance", "stack_id": child, "repository": "a"},
            "api": {"type": "AWS::Lambda::Function", "stack_id": "two", "repository": "b"},
            "tf": {"type": "AWS::S3::Bucket", "stack_id": "tf", "input_type": "terraform"},
        },
        "cfn": {
            "one": {
                "file": "infra/app.yaml",
                "stack_name": "Service",
                "fields": {"Label": {"choices": [SECRET]}},
                "children": {
                    child: {"file": "db.yaml", "stack_name": "DB", "fields": {"key": SECRET}},
                    "one/Other": {"file": "unselected.yaml"},
                },
            },
            "two": {"file": "infra/app.yaml", "region": "us-east-1"},
        },
    }
    result = preview(data, Options(), None)
    assert result["stacks"] == [child, "two"]
    assert result["stack_sources"] == {
        child: {
            "repository": "a",
            "file": "db.yaml",
            "stack_name": "DB",
            "root_file": "infra/app.yaml",
            "root_name": "Service",
        },
        "two": {"repository": "b", "file": "infra/app.yaml"},
    }
    assert SECRET not in json.dumps(result)


def test_preview_rejects_changed_destination_or_limits(tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", raising=False)
    ui = client(tmp_path)
    opts = {
        "ai": True,
        "provider": "bedrock",
        "bedrock_model": "demo",
        "bedrock_profile": "first",
        "bedrock_region": "ap-northeast-1",
        "input_rate": "1",
        "output_rate": "2",
        "budget_usd": "1",
        "account": "111111111111",
        "region": "us-east-1",
    }
    preview = ui.post("/api/preview", json=opts).json()
    run = {**opts, "preview_digest": preview["preview_digest"]}
    outbound = Mock()
    monkeypatch.setattr("archscope.web.execute", outbound)
    for change in (
        {"bedrock_region": "us-east-1"},
        {"bedrock_profile": "second"},
        {"bedrock_count_tokens": True},
        {"mode": "inventory"},
        {"investigation": True},
        {"budget_usd": "2"},
        {"monthly_usd": "5"},
        {"input_rate": "2"},
    ):
        assert ui.post("/api/runs", json={**run, **change}).status_code == 422, change
    outbound.assert_not_called()
    assert ui.post("/api/runs", json=run).is_success
    outbound.assert_called_once()


def test_inventory_preview_allows_later_bindings_and_focus(tmp_path, monkeypatch):
    ui = client(tmp_path)
    opts = {
        "mode": "inventory",
        "account": "111111111111",
        "region": "us-east-1",
        "ai": True,
        "provider": "mock",
        "investigation": True,
    }
    preview = ui.post("/api/preview", json=opts).json()
    node = next(iter(preview["nodes"]))
    run = {
        **opts,
        "preview_digest": preview["preview_digest"],
        "mode": "verify",
        "mapping": {node: "id"},
        "stacks": {preview["stacks"][0]: "deployed"},
        "plan": {"aws_s3_bucket.example": "bucket"},
        "focus": node,
    }
    outbound = Mock()
    monkeypatch.setattr("archscope.web.execute", outbound)
    for change in ({"rounds": 3}, {"limit": 100}, {"cache_minutes": 5}):
        assert ui.post("/api/runs", json={**run, **change}).status_code == 422, change
    outbound.assert_not_called()
    assert ui.post("/api/runs", json=run).is_success
    outbound.assert_called_once()


def test_offline(tmp_path):
    ui = client(tmp_path, "personal")
    cfg = ui.get("/api/defaults").json()
    assert cfg["providers"] == ["codex", "openai", "mock"]
    assert ui.post("/api/preview", json={"ai": True}).json()["provider"] == "codex"
    assert ui.post("/api/preview", json=API).status_code == 200
    assert ui.post("/api/preview", json={"ai": True, "provider": "bedrock"}).status_code == 422
    assert ui.post("/api/runs", json={"ai": True, "provider": "mock"}).status_code == 200
    assert ui.get("/api/runs/1").json()["ai_usage"]["api_attempts"] == 0
    assert not client(tmp_path).get("/api/runs").json()["runs"]


def test_cli(tmp_path):
    output = tmp_path / "output"
    assert (
        main(
            [
                "generate",
                "--repo",
                str(tmp_path),
                "--environment",
                "personal",
                "--ai",
                "assist",
                "--provider",
                "mock",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    data = json.loads((output / "architecture.json").read_text(encoding="utf8"))
    assert data["ai_usage"]["provider"] == "mock"
    assert SECRET not in str(data)


def test_codex(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", SECRET)
    ui = client(tmp_path, "personal")
    options = {"provider": "codex", "ai": True, "codex_model": "demo"}
    requests = ui.post("/api/preview", json=options).json()["requests"]
    assert len(requests) == 1
    monkeypatch.setattr(codex_cli, "executable", lambda: "codex.exe")
    monkeypatch.setattr(
        "subprocess.run",
        Mock(return_value=Mock(returncode=0, stdout=b"", stderr=b"Logged in using ChatGPT")),
    )

    def spawn(cmd, **kwargs):
        assert SECRET not in str(kwargs)
        assert "read-only" in cmd and "--ignore-user-config" in cmd and "--no-subagents" in cmd
        root = kwargs["cwd"]
        assert root != tmp_path and not (root / "app.py").exists()
        assert (root / "schema.json").is_file()
        (root / "result.json").write_text(json.dumps({"proposals": requests}))
        proc = Mock(returncode=0)
        proc.poll.return_value = 0
        proc.communicate.return_value = (
            b'{"type":"turn.completed","usage":{"input_tokens":40,"output_tokens":7}}',
            None,
        )
        spawn.proc = proc
        return Mock(__enter__=Mock(return_value=proc), __exit__=Mock(return_value=False))

    factory = Mock(side_effect=spawn)
    monkeypatch.setattr("subprocess.Popen", factory)
    assert ui.post("/api/provider-check", json=options).status_code == 200
    for i in (1, 2):
        assert ui.post("/api/runs", json=options).status_code == 200
        data = ui.get(f"/api/runs/{i}").json()
        assert len(data["inferred"]) == 1
        assert data["ai_usage"]["provider"] == "codex"
        assert "estimated_usd" not in data["ai_usage"]
        assert data["ai_usage"]["cache_hit"] == (i == 2)
    assert factory.call_count == 1
    raw = spawn.proc.communicate.call_args.kwargs["input"]
    assert SECRET.encode() not in raw and b"app.py" not in raw and b"TABLE_NAME" not in raw
    assert ui.post("/api/runs", json={"ai": True, "provider": "mock"}).status_code == 200
    assert ui.get("/api/runs/3").json()["inferred"] == []


def test_codex_failure(tmp_path, monkeypatch):
    monkeypatch.setattr("archscope.codex_cli.login", Mock(side_effect=ValueError(SECRET)))
    ui = client(tmp_path, "personal")
    assert ui.post("/api/runs", json={"ai": True}).status_code == 200
    data = ui.get("/api/runs/1").json()
    assert SECRET not in str(data) and data["nodes"]
    assert data["diagnostics"][-1]["code"] == "CODEX_SKIPPED"
    assert data["ai_usage"]["api_attempts"] == 0


@pytest.mark.parametrize("investigation", [False, True])
def test_no_openai_attempt_or_reservation_without_credentials(tmp_path, monkeypatch, investigation):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    ui = client(tmp_path, "personal")
    assert ui.post("/api/runs", json={**API, "investigation": investigation}).is_success
    data = ui.get("/api/runs/1").json()
    assert data["ai_usage"]["api_attempts"] == 0
    assert "reserved_usd" not in data["ai_usage"]
    assert Decimal(ui.get("/api/defaults").json()["month_total"]) == 0


@pytest.mark.parametrize("budget,expected", [("0.00001", 1), ("1", 2)])
def test_openai(monkeypatch, budget, expected):
    data = {"candidates": [CANDIDATE], "diagnostics": []}
    opts = Options(**{**API, "budget_usd": budget})

    def send(path, body, timeout, *, key):
        assert key == SECRET
        assert "private-node" not in str(body)
        assert body["text"]["format"]["strict"] is True
        if path == "responses/input_tokens":
            return {"input_tokens": 100}
        assert path == "responses" and body["store"] is False
        return {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": '{"proposals":[]}'}],
                }
            ],
            "usage": {"input_tokens": 100, "output_tokens": 7},
        }

    api = Mock(side_effect=send)
    monkeypatch.setattr(providers, "api_request", api)
    execute(data, opts, opts.check("personal"))
    assert api.call_count == expected
    if expected == 2:
        assert data["ai_usage"]["estimated_usd"] == "0.000121"
    else:
        assert data["diagnostics"][-1]["code"] == "OPENAI_SKIPPED"


@pytest.mark.parametrize(
    "saved,request_limit,run_limit,allowed",
    [
        ("0.002059", "1", "1", False),
        ("1", "0.002059", "1", False),
        ("1", "1", "0.002059", False),
        ("0", "", "1", False),
        ("0.002060", "0.002060", "0.002060", True),
    ],
)
def test_saved_and_request_caps(tmp_path, monkeypatch, saved, request_limit, run_limit, allowed):
    ui = client(tmp_path, "personal")
    assert ui.put("/api/preferences", json={"monthly_usd": saved}).is_success
    # 12 input tokens + a 1024-token response at twice the input rate.
    api = Mock(
        side_effect=[
            {"input_tokens": 12},
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": '{"proposals":[]}'}],
                    }
                ],
                "usage": {"input_tokens": 12, "output_tokens": 8},
            },
        ]
    )
    monkeypatch.setattr(providers, "api_request", api)
    opts = {**API, "output_rate": "2", "monthly_usd": request_limit, "budget_usd": run_limit}
    assert ui.post("/api/runs", json=opts).is_success
    paths = [call.args[0] for call in api.call_args_list]
    assert paths == ["responses/input_tokens"] + (["responses"] if allowed else [])
    total = ui.get("/api/defaults").json()["month_total"]
    assert Decimal(total) == (Decimal("0.000028") if allowed else Decimal(0))


@pytest.mark.parametrize("change", ["tighten", "disable_saved", "relax"])
def test_recheck_settings_after_count_before_charge(tmp_path, monkeypatch, change):
    ui = client(tmp_path, "unified")
    initial = {**API, "ai_enabled": True, "monthly_usd": "0" if change == "relax" else "1"}
    revision = (
        ui.put("/api/preferences", json=initial).raise_for_status().json()["settings_revision"]
    )
    request = (
        {"use_saved": True, "settings_revision": revision} if change == "disable_saved" else API
    )

    def count(path, *args, **kwargs):
        if path == "responses/input_tokens":
            new = {
                **initial,
                "monthly_usd": "0" if change == "tighten" else "1",
                "ai_enabled": change != "disable_saved",
            }
            ui.put("/api/preferences", json=new).raise_for_status()
            return {"input_tokens": 10}
        raise AssertionError("inference after a stricter limit or withdrawn permission")

    api = Mock(side_effect=count)
    monkeypatch.setattr(providers, "api_request", api)
    result = ui.post("/api/runs", json=request).raise_for_status().json()
    graph = ui.get(f"/api/runs/{result['id']}").json()
    assert graph["nodes"] and graph["diagnostics"][-1]["code"] == "OPENAI_SKIPPED"
    assert api.call_count == 1 and graph["ai_usage"]["api_attempts"] == 1
    assert Decimal(ui.get("/api/defaults").json()["month_total"]) == 0


@pytest.mark.parametrize("investigation", [False, True])
@pytest.mark.parametrize("outcome", ["ok", "incomplete", "invalid", "missing", "timeout", "denied"])
def test_usage_is_independent_of_proposal_validation(tmp_path, monkeypatch, investigation, outcome):
    ui = client(tmp_path, "personal")
    opts = {
        **API,
        "output_rate": "2",
        "investigation": investigation,
        "monthly_usd": "0.001" if outcome == "denied" else "1",
    }
    answer = {"proposals": []}
    if investigation:
        answer["action"] = "stop"
    if outcome == "invalid":
        answer["proposals"] = [{"untrusted": SECRET}]
    response = {
        "status": "incomplete" if outcome == "incomplete" else "completed",
        "usage": {"input_tokens": 12, "output_tokens": 1024 if outcome == "incomplete" else 8},
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(answer)}]}
        ],
    }
    if outcome == "missing":
        response["usage"] = None
    api = Mock(
        side_effect=[
            {"input_tokens": 12},
            TimeoutError(SECRET) if outcome == "timeout" else response,
        ]
    )
    monkeypatch.setattr(providers, "api_request", api)
    assert ui.post("/api/runs", json=opts).is_success
    data = ui.get("/api/runs/1").json()
    usage = data["ai_usage"]
    total = Decimal(ui.get("/api/defaults").json()["month_total"])
    assert SECRET not in str(data) and data["inferred"] == []
    assert usage["api_attempts"] == api.call_count == (1 if outcome == "denied" else 2)
    if outcome == "denied":
        assert total == 0 and "reserved_usd" not in usage
    elif outcome in {"missing", "timeout"}:
        assert total == Decimal(usage["reserved_usd"]) == Decimal("0.00206")
        assert usage["usage_unknown"]
        assert "input_tokens" not in usage and "estimated_usd" not in usage
    else:
        assert usage["input_tokens"] == 12
        assert usage["output_tokens"] == (1024 if outcome == "incomplete" else 8)
        assert (
            total
            == Decimal(usage["estimated_usd"])
            == Decimal("0.00206" if outcome == "incomplete" else "0.000028")
        )
        assert "reserved_usd" not in usage and "usage_unknown" not in usage


def test_later_timeout_keeps_previous_usage_separate_from_reservation(tmp_path, monkeypatch):
    ui = client(tmp_path, "personal")
    first = {
        "status": "completed",
        "usage": {"input_tokens": 12, "output_tokens": 8},
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": '{"action":"e0","proposals":[]}'}],
            }
        ],
    }
    count = {"input_tokens": 12}
    api = Mock(side_effect=[count, first, count, TimeoutError()])
    monkeypatch.setattr(providers, "api_request", api)
    assert ui.post("/api/runs", json={**API, "investigation": True}).is_success
    usage = ui.get("/api/runs/1").json()["ai_usage"]
    assert usage["api_attempts"] == api.call_count == 4
    assert usage["input_tokens"] == 12 and usage["output_tokens"] == 8
    assert usage["usage_unknown"] and Decimal(usage["estimated_usd"]) == Decimal("0.000036")
    assert Decimal(usage["reserved_usd"]) == Decimal("0.003084")
    assert Decimal(ui.get("/api/defaults").json()["month_total"]) == Decimal("0.00312")


def test_no_redirect(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    conn = Mock()
    conn.return_value.getresponse.return_value.status = 302
    monkeypatch.setattr("http.client.HTTPSConnection", conn)
    with pytest.raises(ValueError):
        providers.api_request("models/test", None, 10)
    conn.assert_called_once_with("api.openai.com", timeout=10)
    assert conn.return_value.request.call_count == 1


def test_probe_bedrock(tmp_path, monkeypatch):
    api = Mock()
    monkeypatch.setattr("boto3.Session", api)
    url = "https://vpce-private.bedrock-runtime.us-east-1.vpce.amazonaws.com"
    runtime = api.return_value.client.return_value
    runtime.count_tokens.return_value = {"inputTokens": 2}
    result = client(tmp_path).post(
        "/api/provider-check",
        json={
            **API,
            "provider": "bedrock",
            "bedrock_endpoint": url,
            "bedrock_count_tokens": True,
            "bedrock_region": "us-east-1",
            "bedrock_model": "test",
        },
    )
    assert result.status_code == 200
    assert api.return_value.client.call_args.kwargs["endpoint_url"] == url
    runtime.converse.assert_not_called()


def test_codex_plan(monkeypatch, tmp_path):
    def infer(runtime, prompt, schema):
        assert "action" in schema["required"]
        assert SECRET not in prompt and "app.py" not in prompt
        return '{"action":"stop","proposals":[]}', {"input_tokens": 26, "output_tokens": 8}

    monkeypatch.setattr(codex_cli, "infer", infer)
    ui = client(tmp_path, "personal")
    assert (
        ui.post(
            "/api/runs",
            json={"ai": True, "investigation": True, "provider": "codex", "budget_usd": ""},
        ).status_code
        == 200
    )
    data = ui.get("/api/runs/1").json()
    assert data["investigation"]["reason"] == "complete"
    assert data["ai_usage"]["input_tokens"] == 26
    assert "estimated_usd" not in data["ai_usage"]


def test_subscription_only(monkeypatch):
    monkeypatch.setattr(codex_cli, "executable", lambda: "codex.exe")
    monkeypatch.setattr(
        "subprocess.run",
        Mock(return_value=Mock(returncode=0, stdout=b"Logged in using API key", stderr=b"")),
    )
    with pytest.raises(ValueError):
        codex_cli.login()


def test_timeout_and_cleanup(monkeypatch):
    monkeypatch.setattr(codex_cli, "login", lambda: "codex.exe")
    process = Mock()
    process.poll.return_value = None
    process.communicate.side_effect = [codex_cli.subprocess.TimeoutExpired("test", 1), (b"", None)]
    popen = Mock(
        return_value=Mock(__enter__=Mock(return_value=process), __exit__=Mock(return_value=False))
    )
    monkeypatch.setattr("subprocess.Popen", popen)
    monkeypatch.setattr(codex_cli, "monotonic", Mock(side_effect=[0, 0, 400]))
    with pytest.raises(TimeoutError):
        codex_cli.infer(Options(ai=True).check("personal"), "test", {})
    process.kill.assert_called_once()
    assert not popen.call_args.kwargs["cwd"].exists()


def test_mock_check_only(tmp_path):
    assert (
        main(
            [
                "generate",
                "--repo",
                str(tmp_path / "absent"),
                "--check-provider",
                "--provider",
                "mock",
            ]
        )
        == 0
    )


def test_desktop_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramW6432", str(tmp_path))
    monkeypatch.setattr(codex_cli.os, "get_exec_path", list)
    names = [f"OpenAI.Codex_26.{v}.1.0_x64__2p2nqsd0c76g0" for v in (9, 10, 11)]
    names.append("OpenAI.Codex_26.12.1.0_x64__unexpected")
    monkeypatch.setattr(codex_cli, "desktop_packages", lambda: names)

    def binary(folder):
        folder.mkdir(parents=True)
        f = folder / "codex.exe"
        f.touch(mode=0o755)
        return str(f)

    files = [
        binary(tmp_path / "WindowsApps" / n / "app" / "resources") for n in names if n != names[2]
    ]
    assert codex_cli.executable() == files[1]
    local = tmp_path / "bin"
    monkeypatch.setattr(codex_cli.os, "get_exec_path", lambda: [str(local)])
    binary(local)
    (local / "codex").touch(mode=0o755)
    assert codex_cli.executable() in (str(local / "codex"), str(local / "codex.exe"))


@pytest.mark.parametrize(
    ("error", "hint"),
    [
        (codex_cli.MissingCLI, "見つかりません"),
        (codex_cli.LoginRequired, "ChatGPT"),
        (TimeoutError, "タイムアウト"),
    ],
)
def test_probe_codex_messages(tmp_path, monkeypatch, error, hint):
    monkeypatch.setattr(codex_cli, "login", Mock(side_effect=error(SECRET)))
    response = client(tmp_path, "personal").post(
        "/api/provider-check", json={"ai": True, "provider": "codex"}
    )
    assert response.status_code == 502
    assert hint in response.json()["detail"] and SECRET not in response.text
