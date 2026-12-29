"""Automatic verification uses an explicitly displayed, saved destination only."""

import re
import time
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from archscope import cloud, projects, web

TARGET = {"account": "123456789012", "region": "ap-northeast-1", "profile": "team"}
SECOND = {"account": "222222222222", "region": "us-east-1", "profile": "second"}
API = "/p/demo/api/"
BUCKET = "AWS::S3::Bucket"
STAMP = "2026-07-23T00:00:00+00:00"


def client(root):
    app = web.create_app(
        root, None, root / "test.sqlite", 8765, root, deployment="unified", launcher=True
    )
    ui = TestClient(app, base_url="http://127.0.0.1:8765")
    ui.headers["X-ArchScope"] = re.search('name="session" content="(.*?)"', ui.get("/").text)[1]
    return ui


def register(ui, name="demo", target=TARGET):
    project = {"id": name, "repositories": [{"id": "site", "path": "site"}]}
    if target:
        project["aws"] = {**target, "enabled": True}
    ui.post("/api/projects", json=project).raise_for_status()


def collected(account, region, profile, allowance, **kw):
    return {
        "account": account,
        "region": region,
        "timestamp": STAMP,
        "source": "live",
        "calls": 1,
        "coverage": {BUCKET: "complete"},
        "items": [{"id": "orders", "type": BUCKET, "properties": {}}],
    }


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("unexpected AWS")))
    monkeypatch.setattr(cloud, "collect", Mock(side_effect=collected))
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "bucket.yml").write_text(
        "Resources:\n  Orders:\n    Type: AWS::S3::Bucket\n    Properties:\n      BucketName: orders\n"
    )
    app = client(tmp_path)
    register(app)
    return app


def signed(ui, api=API):
    state = ui.get(api + "runs").raise_for_status().json()
    return {
        "use_saved": True,
        "settings_revision": state["settings_revision"],
        "verify_on_run": True,
    }


def prepare(ui, api=API):
    request = signed(ui, api)
    result = ui.post(api + "preview", json=request).raise_for_status().json()
    return {**request, "preview_digest": result["preview_digest"]}


def graph(ui, payload, api=API):
    key = ui.post(api + "jobs", json=payload).raise_for_status().json()["job"]
    for _ in range(200):
        job = ui.get(api + "jobs/" + key).raise_for_status().json()
        if job["status"] != "running":
            break
        time.sleep(0.01)
    assert job["status"] == "completed", job
    return ui.get(api + "runs/" + str(job["run"])).raise_for_status().json()


def test_primary_preview_cache_local_and_history(ui, tmp_path):
    settings = {
        **TARGET,
        "verify_on_run": True,
        "limit": 14,
        "cache_minutes": 3,
        "additional": [SECOND],
        "instruction": "temporary",
    }
    active = {**TARGET, "limit": 14, "cache_minutes": 3}
    response = ui.put(API + "preferences", json=settings).raise_for_status().json()
    assert response["active_aws"] == active
    ui = client(tmp_path)
    assert ui.get(API + "runs").json()["active_aws"] == active
    payload = prepare(ui)
    cloud.collect.assert_not_called()
    data = graph(ui, payload)
    assert "targets" not in data and "ai_usage" not in data
    assert data["comparison"][0]["status"] == "present"
    assert data["inventory"]["source"] == "live"
    assert cloud.collect.call_count == 1
    assert cloud.collect.call_args.args == ("123456789012", "ap-northeast-1", "team", 14)
    assert not any(k in str(data["inventory"]) for k in ("profile", "temporary", "second"))
    local = graph(ui, {"mode": "local", "ai": False})
    assert "inventory" not in local
    path = tmp_path / "site" / "bucket.yml"
    path.write_text(path.read_text().replace("orders", "returns"))
    again = graph(ui, prepare(ui))
    assert again["comparison"][0]["status"] == "unknown"
    assert again["inventory"]["cached"] and again["inventory"]["calls"] == 0
    assert again["inventory"]["timestamp"] == STAMP
    assert cloud.collect.call_count == 1
    ui.put(API + "preferences", json={**SECOND, "verify_on_run": False}).raise_for_status()
    assert ui.get(API + "runs").json()["active_aws"] is None
    assert ui.get(API + "runs/1").json()["inventory"]["account"] == TARGET["account"]
    assert ui.post(API + "jobs", json=payload).status_code == 409
    assert ui.post(API + "preview", json=signed(ui)).status_code == 409
    assert cloud.collect.call_count == 1


def test_old_request_and_unconfigured_project_are_local(ui):
    basic = signed(ui)
    basic.pop("verify_on_run")
    for opts in (
        {},
        basic,
        {"mode": "local", "ai": False, "cfn_inputs": {}},
        {"verify_on_run": True},
    ):
        assert "inventory" not in graph(ui, opts)
    register(ui, "other", None)
    api = "/p/other/api/"
    assert ui.get(api + "runs").json()["active_aws"] is None
    assert ui.post(api + "preview", json=signed(ui, api)).status_code == 409
    cloud.collect.assert_not_called()


def test_project_and_region_isolation(ui):
    register(ui, "example", SECOND)
    api = "/p/example/api/"
    first = prepare(ui)
    second = prepare(ui, api)
    assert ui.post(api + "jobs", json=first).status_code == 409
    assert graph(ui, second, api)["inventory"]["region"] == "us-east-1"
    assert graph(ui, first)["inventory"]["region"] == "ap-northeast-1"
    assert [c.args[2] for c in cloud.collect.call_args_list] == ["second", "team"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"additional": [SECOND]},
        {"ai": True},
        {"profile": "unsaved"},
        {"mode": "local"},
        {"instruction": "temporary"},
        {"mapping": {"x": "x"}},
    ],
)
def test_no_unshown_overrides(ui, overrides):
    payload = {**signed(ui), **overrides}
    assert ui.post(API + "preview", json=payload).status_code == 422
    assert ui.post(API + "runs", json=payload).status_code == 422
    cloud.collect.assert_not_called()


def test_check_inputs_again_before_acquisition(ui, tmp_path):
    payload = prepare(ui)
    assert ui.post(API + "jobs", json=signed(ui)).status_code == 422
    assert (
        ui.post(
            API + "runs", json={**payload, "cfn_inputs": {"unused": {"region": "us-east-1"}}}
        ).status_code
        == 422
    )
    path = tmp_path / "site" / "bucket.yml"
    path.write_text(path.read_text().replace("orders", "returns"))
    assert ui.post(API + "runs", json=payload).status_code == 422
    cloud.collect.assert_not_called()


def test_recheck_settings_after_static_scan(ui, monkeypatch):
    payload = prepare(ui)
    original = web.analyze_single

    def change(*a, **kw):
        data = original(*a, **kw)
        ui.put(API + "preferences", json={**SECOND, "verify_on_run": True}).raise_for_status()
        return data

    monkeypatch.setattr(web, "analyze_single", change)
    assert ui.post(API + "runs", json=payload).status_code == 409
    cloud.collect.assert_not_called()


def test_saved_ai_is_independent_and_secondary_targets_are_never_used(ui, monkeypatch):
    opts = {
        **TARGET,
        "verify_on_run": True,
        "ai_enabled": True,
        "provider": "mock",
        "additional": [SECOND],
    }
    ui.put(API + "preferences", json=opts).raise_for_status()
    payload = prepare(ui)
    enrich = Mock(wraps=cloud.enrich)
    monkeypatch.setattr(cloud, "enrich", enrich)
    enrich.assert_not_called()
    data = graph(ui, payload)
    assert data["inventory"]["account"] == TARGET["account"]
    assert enrich.call_count == cloud.collect.call_count == 1

    def disable(*a, **kw):
        ui.put(API + "preferences", json={**opts, "ai_enabled": False}).raise_for_status()
        return collected(*a, **kw)

    cloud.collect.side_effect = disable
    assert ui.post(API + "runs", json=payload).status_code == 409
    assert enrich.call_count == 1


@pytest.mark.parametrize("failure", [ValueError("account mismatch"), OSError("PRIVATE_PROFILE")])
def test_failed_primary_preserves_static_without_fallback(ui, failure):
    cloud.collect.side_effect = failure
    result = graph(ui, prepare(ui))
    assert result["nodes"] and result["metadata"]["partial"] and "comparison" not in result
    assert result["targets"][0]["region"] == TARGET["region"]
    assert "PRIVATE_PROFILE" not in str(result)
    assert cloud.collect.call_count == 1


def test_saved_ai_keeps_only_explicit_cfn_overrides():
    settings = {"ai_enabled": True, "provider": "mock"}
    overrides = {"stack": {"parameters": {"Tier": "dev"}}}
    request = cloud.Options(
        use_saved=True,
        settings_revision=projects.settings_revision("p", settings),
        cfn_inputs=overrides,
    )
    options, runtime, invalid = projects.saved_run("p", settings, request, "unified")
    assert runtime.provider == "mock" and not invalid
    assert options.model_dump(exclude_unset=True)["cfn_inputs"] == overrides


def test_manual_profile_check_does_not_launch_analysis_or_echo_credentials(
    ui, profile_verification
):
    from archscope.aws_cli import ProfileError

    url = "aws/profile-check"
    with TestClient(ui.app, base_url="http://127.0.0.1:8765") as other:
        assert other.post("/api/" + url, json=TARGET).status_code == 403
    assert ui.post(API + url, json={**TARGET, "other": "PRIVATE"}).status_code == 422
    profile_verification.assert_not_called()
    for root in ["/api/", API]:
        profile_verification.return_value = True
        result = ui.post(root + url, json=TARGET).raise_for_status().json()
        assert result["renewed"] and "SSO" in result["message"]
        assert "team" not in str(result) and TARGET["account"] not in str(result)
        assert profile_verification.call_args.args == ("team", TARGET["account"], TARGET["region"])
    profile_verification.side_effect = ProfileError("cli_not_found")
    result = ui.post(API + url, json=TARGET)
    assert result.status_code == 422 and "AWS CLI v2" in result.json()["detail"]
    cloud.collect.assert_not_called()


def test_profile_check_only_for_live_execution_and_before_cached_inventory(
    ui, profile_verification
):
    from archscope.aws_cli import ProfileError

    opts = {**TARGET, "mode": "verify", "cache_minutes": 10}
    ui.post(API + "preview", json=opts).raise_for_status()
    ui.post(API + "runs", json={"mode": "local"}).raise_for_status()
    profile_verification.assert_not_called()
    for _ in range(2):
        ui.post(API + "runs", json=opts).raise_for_status()
    assert profile_verification.call_count == 2 and cloud.collect.call_count == 1
    profile_verification.side_effect = ProfileError("account_mismatch")
    run = ui.post(API + "runs", json=opts).raise_for_status().json()
    data = ui.get(API + "runs/" + str(run["id"])).raise_for_status().json()
    assert data["metadata"]["partial"] and "inventory" not in data
    assert data["diagnostics"][-1]["reason"] == "account_mismatch"
    assert "inventory" not in data["targets"][0]
    assert cloud.collect.call_count == 1


def test_preflight_saved_target_and_stack_read(ui, profile_verification):
    from archscope.aws_cli import ProfileError

    payload = prepare(ui)
    profile_verification.assert_not_called()
    profile_verification.side_effect = ProfileError("sso_failed")
    result = ui.post(API + "runs", json=payload).raise_for_status().json()
    assert profile_verification.call_args.args == ("team", TARGET["account"], TARGET["region"])
    data = ui.get(API + "runs/" + str(result["id"])).raise_for_status().json()
    assert "SSO" in data["diagnostics"][-1]["scope"]
    assert data["metadata"]["partial"]
    result = ui.post(API + "cfn/stacks", json=TARGET)
    assert result.status_code == 422 and "SSO" in result.json()["detail"]
    assert profile_verification.call_count == 2
    cloud.collect.assert_not_called()


def test_aws_failed_target_is_isolated_after_cli_check(ui, profile_verification):
    from archscope.aws_cli import ProfileError

    profile_verification.side_effect = [ProfileError("connection"), False]
    opts = {**TARGET, "mode": "verify", "additional": [SECOND]}
    result = ui.post(API + "runs", json=opts).raise_for_status().json()
    data = ui.get(API + "runs/" + str(result["id"])).raise_for_status().json()
    assert data["metadata"]["partial"]
    assert "inventory" not in data["targets"][0] and data["targets"][1]["inventory"]
    assert [c.args[0] for c in profile_verification.call_args_list] == ["team", "second"]
    assert [c.args[2] for c in cloud.collect.call_args_list] == ["second"]


def test_changed_settings_prevent_sso_for_obsolete_profile(profile_verification):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from archscope.profile_check import preflight

    checks = []

    def validate():
        checks.append(True)
        if len(checks) > 1:
            raise HTTPException(409, "changed settings")

    def expired(*_args, stage, **_kwargs):
        stage("STS")
        stage("SSO")
        pytest.fail("stale login")

    progress = SimpleNamespace(check=lambda: None, check_selection=validate)
    profile_verification.side_effect = expired
    with pytest.raises(HTTPException) as error:
        preflight(SimpleNamespace(**TARGET), progress)
    assert error.value.status_code == 409 and progress.stage == "STS"
