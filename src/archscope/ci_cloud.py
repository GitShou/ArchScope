"""Protected GitLab job for optional live checks. Never modifies the static report."""

import argparse
import json
import os
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.credentials import CredentialResolver
from botocore.exceptions import ClientError, EndpointConnectionError
from botocore.session import Session
from botocore.tokens import TokenProviderChain

from .analysis import analyze_project
from .assist import assist, prepare
from .aws import ERRORS, account_mismatch, collect, compare
from .bedrock import Runtime
from .connections import valid_profile, valid_target
from .limits import BudgetExceeded


@dataclass(frozen=True)
class Settings:
    account: str
    region: str
    profile: str
    role: str
    token: str = field(repr=False)
    vpce: str | None
    limit: int | None
    runtime: Runtime | None


def _failure(code):
    return {"status": "failed", "code": code}


def _settings():
    env = os.environ

    def option(name):
        return env.get("ARCHSCOPE_CI_" + name, "")

    mode = option("MODE")
    if not mode:
        return {"status": "disabled", "code": "CI_CLOUD_DISABLED"}
    if mode not in {"verify", "bedrock", "both"}:
        return _failure("CI_MODE_INVALID")
    # CI variables are a guard, not proof of identity. STS applies the IAM
    # trust policy on the signed issuer, audience and subject.
    if (
        env.get("GITLAB_CI") != "true"
        or env.get("CI_PIPELINE_SOURCE") not in {"push", "web", "schedule"}
        or env.get("CI_COMMIT_REF_PROTECTED") != "true"
        or not env.get("CI_DEFAULT_BRANCH")
        or env.get("CI_COMMIT_BRANCH") != env["CI_DEFAULT_BRANCH"]
        or env.get("CI_COMMIT_REF_NAME") != env["CI_DEFAULT_BRANCH"]
        or env.get("CI_COMMIT_TAG")
        or env.get("CI_MERGE_REQUEST_IID")
        or not re.fullmatch(r"[1-9][0-9]*", option("PROJECT_ID"))
        or option("PROJECT_ID") != env.get("CI_PROJECT_ID")
    ):
        return _failure("CI_CONTEXT_DENIED")

    account, region = option("ACCOUNT"), option("REGION")
    role, profile, token = option("ROLE_ARN"), option("PROFILE"), option("ID_TOKEN")
    if (
        not valid_target(account, region)
        or region.startswith(("cn-", "us-gov-", "us-iso"))
        or not re.fullmatch(
            rf"arn:aws:iam::{account}:role/(?:[\w+=,.@-]+/)*[\w+=,.@-]+", role, re.ASCII
        )
        or not valid_profile(profile)
        or not re.fullmatch(r"[A-Za-z0-9_@+.-]{2,64}", profile)
        or profile == "default"
        or not 4 <= len(token) <= 20000
        or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token)
    ):
        return _failure("CI_IDENTITY_INVALID")
    limit = None
    if mode in {"verify", "both"}:
        raw = option("API_LIMIT")
        if not re.fullmatch(r"[1-9][0-9]{0,3}", raw) or not valid_target(account, region, int(raw)):
            return _failure("CI_API_LIMIT_INVALID")
        limit = int(raw)

    vpce = None
    runtime = None
    if mode in {"bedrock", "both"}:
        endpoint, model = option("BEDROCK_ENDPOINT"), option("BEDROCK_MODEL")
        match = re.match(r"https://(vpce-[0-9a-f]{8,17})[-.]", endpoint)
        if (
            not match
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,254}", model)
            or not all(
                re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,6})?", option(key))
                for key in ("INPUT_RATE", "OUTPUT_RATE", "BUDGET_USD")
            )
        ):
            return _failure("CI_BEDROCK_INVALID")
        vpce = match[1]
        try:
            runtime = Runtime(
                SimpleNamespace(
                    bedrock_endpoint=endpoint,
                    bedrock_model=model,
                    bedrock_profile=profile,
                    bedrock_region=region,
                    bedrock_count_tokens=True,
                    input_rate=option("INPUT_RATE"),
                    output_rate=option("OUTPUT_RATE"),
                    budget_usd=option("BUDGET_USD"),
                )
            )
        except ValueError:
            return _failure("CI_BEDROCK_INVALID")
    return Settings(account, region, profile, role, token, vpce, limit, runtime)


def _isolated(region, **credentials):
    # Never load a developer's profile, custom SDK models, credential_process
    # or a profile-specified endpoint on the runner.
    core = Session()
    core.register_component("credential_provider", CredentialResolver([]))
    core.register_component("token_provider", TokenProviderChain())
    for name, value in {
        "config_file": os.devnull,
        "credentials_file": os.devnull,
        "profile": None,
        "data_path": "",
        "ca_bundle": None,
        "auth_scheme_preference": "sigv4",
    }.items():
        core.get_component("config_store").set_config_variable(name, value)
    return boto3.Session(botocore_session=core, region_name=region, **credentials)


def _assume(settings, *, inference):
    region = settings.region
    policy: dict[str, str | list[dict[str, str]]]
    if inference:
        policy = {
            "Policy": json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": ["bedrock:CountTokens", "bedrock:InvokeModel"],
                            "Resource": "*",
                            "Condition": {"StringEquals": {"aws:SourceVpce": settings.vpce}},
                        }
                    ],
                }
            )
        }
    else:
        policy = {"PolicyArns": [{"arn": "arn:aws:iam::aws:policy/ReadOnlyAccess"}]}
    # UNSIGNED is required by Web Identity, and suppresses the ordinary AWS
    # credential chain. All subsequent calls use only the returned credentials.
    client = _isolated(region).client(
        "sts",
        endpoint_url=f"https://sts.{region}.amazonaws.com",
        config=Config(
            signature_version=UNSIGNED,
            ignore_configured_endpoint_urls=True,
            retries={"total_max_attempts": 1},
            connect_timeout=4,
            read_timeout=12,
        ),
    )
    response = client.assume_role_with_web_identity(
        RoleArn=settings.role,
        RoleSessionName=settings.profile,
        WebIdentityToken=settings.token,
        DurationSeconds=900,
        **policy,
    )
    name = settings.role.rsplit("/", 1)[-1]
    if (
        response["AssumedRoleUser"]["Arn"]
        != f"arn:aws:sts::{settings.account}:assumed-role/{name}/{settings.profile}"
    ):
        raise ValueError("identity")
    keys = response["Credentials"]
    if not all(
        isinstance(keys[k], str) and keys[k]
        for k in ("AccessKeyId", "SecretAccessKey", "SessionToken")
    ):
        raise ValueError("identity")
    return _isolated(
        region,
        aws_access_key_id=keys["AccessKeyId"],
        aws_secret_access_key=keys["SecretAccessKey"],
        aws_session_token=keys["SessionToken"],
    )


def _verify(settings, session, graph):
    try:
        snapshot = collect(settings.account, settings.region, session=session, limit=settings.limit)
        rows = compare(graph["nodes"], snapshot, {})
    except (*ERRORS, ValueError, OSError, TypeError, KeyError) as error:
        return _failure("AWS_ACCOUNT_MISMATCH" if account_mismatch(error) else "AWS_FETCH_FAILED")
    result = {
        "status": "completed",
        "calls": snapshot["calls"],
        "resources": len(snapshot["items"]),
        "comparison": dict(Counter(row["status"] for row in rows)),
    }
    failures = snapshot.get("failures", [])
    if (
        failures
        or not snapshot["coverage"]
        or any(v != "complete" for v in snapshot["coverage"].values())
    ):
        result.update(_failure("AWS_PARTIAL"))
        result["failures"] = dict(Counter(row["reason"] for row in failures))
    return result


def _infer(runtime, session, rows):
    runtime.session = session
    try:
        inferred, _ = assist(rows, runtime.model, runtime.region, ":memory:", client=runtime)
        result = {"status": "completed", "inferred": len(inferred)}
    except EndpointConnectionError:
        result = _failure("BEDROCK_ENDPOINT_UNREACHABLE")
    except ClientError:
        result = _failure("BEDROCK_API_FAILED")
    except (*ERRORS, ValueError, OSError, TypeError, KeyError, IndexError, sqlite3.Error) as error:
        result = _failure(
            "BEDROCK_BUDGET" if isinstance(error, BudgetExceeded) else "BEDROCK_FAILED"
        )
    result["calls"] = runtime.calls
    runtime.usage.report(result, metered=True)
    return result


def _run(graph, settings):
    if not graph.get("nodes") or graph.get("metadata", {}).get("partial"):
        return _failure("CI_STATIC_INCOMPLETE")
    result = {"status": "completed"}
    rows = graph.get("candidates")
    for kind, enabled in (("verify", settings.limit), ("bedrock", settings.runtime)):
        if not enabled:
            continue
        if kind == "bedrock":
            if not rows:
                return {**result, **_failure("BEDROCK_NO_CANDIDATES")}
            try:
                prepare(rows)
            except (ValueError, KeyError, TypeError):
                return {**result, **_failure("BEDROCK_INVALID_CANDIDATES")}
        try:
            session = _assume(settings, inference=kind == "bedrock")
            if not session:
                return {**result, **_failure("CI_WEB_IDENTITY_FAILED")}
        except (*ERRORS, ValueError, OSError, TypeError, KeyError):
            return {**result, **_failure("CI_WEB_IDENTITY_FAILED")}
        step = (
            _verify(settings, session, graph)
            if kind == "verify"
            else _infer(settings.runtime, session, rows)
        )
        result[kind] = step
        if step["status"] == "failed":
            return {**result, **_failure(step["code"])}
    return result


def run(graph):
    """Return only counts and stable codes, never the graph, identifiers or SDK errors."""
    settings = _settings()
    return settings if isinstance(settings, dict) else _run(graph, settings)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    args = parser.parse_args(argv)
    settings = _settings()
    if isinstance(settings, dict):
        result = settings
    else:
        try:
            repo = args.repo.resolve(strict=True)
            if not repo.is_dir() or repo != Path(os.environ["CI_PROJECT_DIR"]).resolve(strict=True):
                raise ValueError("project")
            graph = analyze_project(repo, None, preview=settings.runtime is not None)
        except Exception:  # noqa: BLE001 - do not log input paths or parser messages
            result = _failure("CI_STATIC_FAILED")
        else:
            try:
                result = _run(graph, settings)
            except Exception:  # noqa: BLE001
                # CI logs must not include stack frames, SDK details, paths or credentials.
                result = _failure("CI_CLOUD_FAILED")
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
