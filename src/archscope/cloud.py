"""Web-only settings. Never accept credentials or endpoint URLs from analyzed files."""

import hashlib
import json
import re
from functools import partial
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .assist import prepare
from .aws import ERRORS, account_mismatch, collect, compare
from .bedrock import enrich
from .connections import (
    ACCOUNT,
    MAX_API_CALLS,
    bedrock_defaults,
    provider_name,
    standard_bedrock_endpoint,
    valid_profile,
    valid_target,
)
from .investigate import Progress, intent, investigate
from .investigation_models import configure_switch, model_schedule
from .limits import inventory
from .profile_check import ProfileError, preflight, profile_failure
from .providers import record, select
from .reconciliation import (
    failed_target,
    record_coverage,
    resource_names,
    stack_ids,
    validate_bindings,
)


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    account: str = ""
    region: str = ""
    profile: str | None = None
    stacks: dict[str, str] = Field(default_factory=dict, max_length=100)
    plan: dict[str, str] = Field(default_factory=dict)
    mapping: dict[str, str] = Field(default_factory=dict)

    def validate_target(self):
        if not valid_target(self.account, self.region):
            raise HTTPException(
                422, "AWSアカウントは12桁、リージョンは ap-northeast-1 等で指定してください"
            )


class CfnInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: str = Field(default="", max_length=40)
    stack_name: str | None = Field(default=None, pattern=r"^[a-zA-Z][a-zA-Z0-9-]{0,127}$")
    account_id: str | None = Field(default=None, pattern=rf"^{ACCOUNT}$")
    parameters: dict[str, str] = Field(default_factory=dict, max_length=200)


class Options(Target):
    use_saved: bool = Field(default=False, strict=True)
    settings_revision: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    ai_enabled: bool | None = Field(default=None, strict=True)
    mcp_enabled: bool | None = Field(default=None, strict=True)
    verify_on_run: bool | None = Field(default=None, strict=True)
    preview_digest: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    cfn_inputs: dict[str, CfnInput] = Field(default_factory=dict, max_length=200)
    cache_minutes: int = Field(default=0, ge=0, le=1440)
    monthly_usd: str = Field(default="", pattern=r"^(?:[0-9]{1,7}(?:\.[0-9]{1,6})?)?$")
    mode: Literal["local", "offline", "inventory", "verify"] = "local"
    limit: int = Field(default=MAX_API_CALLS, ge=1, le=MAX_API_CALLS)
    additional: list[Target] = Field(default_factory=list, max_length=99)
    provider: Literal["bedrock", "openai", "codex", "mock", ""] = ""
    codex_model: str = ""
    openai_model: str = ""
    ai_timeout: int = Field(default=300, ge=5, le=900)
    ai: bool = Field(default=False, strict=True)
    bedrock_profile: str | None = None
    bedrock_region: str = ""
    bedrock_endpoint: str | None = None
    bedrock_model: str = ""
    bedrock_count_tokens: bool = Field(default=False, strict=True)
    input_rate: str = ""
    output_rate: str = ""
    budget_usd: str = ""

    review_relations: bool = Field(default=False, strict=True)
    investigation: bool = Field(default=False, strict=True)
    instruction: str = Field(default="", max_length=500)
    rounds: int = Field(default=5, ge=1, le=10)
    switch_round: int = Field(default=0, ge=0, le=10, strict=True)
    switch_model: str = Field(default="", max_length=2048)
    switch_input_rate: str = Field(default="", max_length=64)
    switch_output_rate: str = Field(default="", max_length=64)
    focus: str = ""
    auto_model: bool = Field(default=False, strict=True)
    haiku: str = ""
    sonnet: str = ""
    opus: str = ""

    def validate_aws(self) -> None:
        if self.mode not in ("inventory", "verify"):
            return
        targets = [self, *self.additional]
        for target in targets:
            target.validate_target()
            if self.mode == "verify" and (
                not all(target.mapping.values())
                or any(
                    not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,127}", x)
                    for x in target.stacks.values()
                )
            ):
                raise HTTPException(422, "物理IDまたはスタック名を確認してください")
        if len({(t.account, t.region) for t in targets}) != len(targets):
            raise HTTPException(422, "同じアカウントとリージョンが重複しています")
        if self.limit < len(targets):
            raise HTTPException(422, "API上限を対象数以上に設定してください")

    def check(self, env="company"):
        self.validate_aws()
        if (
            env == "unified"
            and self.mode in ("inventory", "verify")
            and not all(valid_profile(t.profile) for t in (self, *self.additional))
        ):
            raise HTTPException(422, "各照合先に AWS プロファイルを指定してください")
        if self.investigation and (not self.ai or self.additional):
            raise HTTPException(422, "自律調査ではAIを有効にして単一対象を指定してください")
        if self.switch_round and (
            not self.investigation or not 2 <= self.switch_round <= self.rounds
        ):
            raise HTTPException(422, "モデル切替は自律調査の2ラウンド目から最終ラウンドまでです")
        if self.ai:
            model = self.bedrock_model
            if self.auto_model:
                model = (
                    self.opus
                    if self.investigation
                    else self.haiku
                    if "summary" in intent(self.instruction)
                    else self.sonnet
                )
            using_bedrock = (self.provider or provider_name(None, env)) == "bedrock"
            effective = self.model_copy(
                update={
                    "bedrock_model": model,
                    "bedrock_endpoint": self.runtime_endpoint(env) if using_bedrock else None,
                    "bedrock_profile": self.bedrock_profile or None,
                }
            )
            try:
                runtime = select(effective, env)
                if self.switch_round:
                    configure_switch(runtime, effective, env)
                return runtime
            except ValueError as exc:
                raise HTTPException(
                    422, "この環境で許可されたAI接続先・モデル・単価・予算を確認してください"
                ) from exc
        return None

    def runtime_endpoint(self, env: str) -> str | None:
        if env != "unified":
            return self.bedrock_endpoint or bedrock_defaults(env).endpoint
        if not valid_profile(self.bedrock_profile) or self.bedrock_endpoint is None:
            raise HTTPException(422, "Bedrock のプロファイルと接続先を指定してください")
        try:
            return self.bedrock_endpoint or standard_bedrock_endpoint(self.bedrock_region)
        except ValueError as exc:
            raise HTTPException(422, "Bedrock のリージョンを確認してください") from exc


def _stack_sources(data: dict, stacks: list[str]) -> dict[str, dict[str, str]]:
    """Label only preview targets, without exposing the template input schema."""
    roots = data.get("cfn", {})
    repositories = {
        node["stack_id"]: node["repository"]
        for node in data["nodes"].values()
        if node.get("stack_id") and node.get("repository")
    }
    sources = {}
    for key in stacks:
        root_id, _, child = key.partition("/")
        root = roots.get(root_id)
        if not root:
            continue
        template = root.get("children", {}).get(key) if child else root
        if not template:
            continue
        source = {"file": template["file"]}
        if repo := repositories.get(key):
            source["repository"] = repo
        if name := template.get("stack_name"):
            source["stack_name"] = name
        if child:
            source["root_file"] = root["file"]
            if name := root.get("stack_name"):
                source["root_name"] = name
        sources[key] = source
    return sources


def preview(data, opts, runtime, *, registration=None):
    stacks = sorted(stack_ids(data["nodes"]))
    result = {
        "stacks": stacks,
        "stack_sources": _stack_sources(data, stacks),
        "nodes": resource_names(data["nodes"]),
        "endpoint": (runtime.url or "リージョン標準") if runtime else None,
        "provider": runtime.provider if runtime else None,
        "model": runtime.model if runtime else None,
        "intent": intent(opts.instruction),
        "requests": prepare(data.get("candidates", [])) if opts.ai else [],
        "diagnostics": len(data["diagnostics"]),
    }
    if runtime and opts.investigation:
        result["model_schedule"] = model_schedule(runtime)
    if opts.investigation:
        from .investigation_plan import make_plan

        result["investigation"] = make_plan(data, data.get("candidates", []), opts.rounds)
    # Verification starts with an inventory preview. Bind every destination,
    # leaving only the later mapping, stacks, plan and focus choices out.
    execution = {
        "mode": "inventory" if opts.mode == "verify" else opts.mode,
        "targets": [(t.account, t.region, t.profile) for t in (opts, *opts.additional)],
        "aws_limits": [opts.limit, opts.cache_minutes],
        "cfn_inputs": {k: v.model_dump(exclude_unset=True) for k, v in opts.cfn_inputs.items()},
        "registration": registration,
    }
    if runtime:
        execution["ai"] = {
            "region": runtime.region,
            "profile": runtime.profile,
            "count_tokens": getattr(runtime, "use_count_tokens", False),
            "timeout": getattr(runtime, "timeout", None),
            "review": opts.review_relations,
            "rounds": opts.rounds if opts.investigation else None,
            "rates": [str(runtime.input_rate), str(runtime.output_rate)],
            "budget": [str(runtime.limit), opts.monthly_usd],
        }
    resources = {
        key: [n.get(k) for k in ("type", "physical_name", "state", "expected", "stack_id")]
        for key, n in data["nodes"].items()
        if key in result["nodes"]
    }
    scope = [
        result,
        execution,
        resources,
        data.get("candidates"),
        data["metadata"].get("revisions"),
    ]
    result["preview_digest"] = hashlib.sha256(
        json.dumps(scope, sort_keys=True).encode()
    ).hexdigest()
    return result


def execute(data, opts, runtime, repo=None, progress=None, *, keep_partial=False):
    progress = progress or Progress()
    progress.stage = "AWS 構成取得"
    if opts.focus and opts.investigation and opts.focus not in data["nodes"]:
        raise HTTPException(422, "調査対象を選び直してください")
    if opts.mode in ("inventory", "verify"):
        targets = [opts, *opts.additional]
        if opts.mode == "verify":
            try:
                for target in targets:
                    validate_bindings(data["nodes"], target.mapping, target.stacks)
            except ValueError as exc:
                raise HTTPException(
                    422, "照合対象が変わりました。再度プレビューしてください"
                ) from exc
        remaining = opts.limit
        results = []
        for index, target in enumerate(targets):
            progress.check()
            # Divide remaining calls fairly. Reserve the full slice on a failed attempt.
            allowance = remaining // (len(targets) - index)
            scope = f"{target.account}/{target.region}"
            try:
                preflight(target, progress)
                snap = inventory(
                    partial(collect, progress=progress), opts, target, allowance, progress
                )
            except InterruptedError:
                raise
            except (ProfileError, ValueError, OSError, *ERRORS) as exc:
                if len(targets) == 1 and not keep_partial:
                    if isinstance(exc, ProfileError):
                        raise profile_failure(exc) from None
                    if account_mismatch(exc):
                        raise HTTPException(
                            422, "AWSアカウントが認証先と一致しません。照会を中止しました"
                        ) from exc
                    raise HTTPException(
                        502, "AWSの認証先、プロファイルまたは接続を確認してください"
                    ) from exc
                detail = scope
                if keep_partial:
                    data["metadata"]["partial"] = True
                    reason = "アカウント不一致" if account_mismatch(exc) else "認証または接続失敗"
                    detail += f"（未取得・{reason}）"
                failure = failed_target(scope, detail, exc)
                if isinstance(exc, ProfileError):
                    failure.update(scope=f"{scope}（未取得・{exc}）", reason=exc.code)
                data["diagnostics"].append(failure)
                results.append(
                    {
                        "account": target.account,
                        "region": target.region,
                        "error": type(exc).__name__,
                    }
                )
                remaining -= allowance
                continue
            remaining -= snap.get("calls", allowance)
            item = {"account": target.account, "region": target.region, "inventory": snap}
            if opts.mode == "verify":
                item["comparison"] = compare(
                    data["nodes"], snap, target.mapping, target.stacks, target.plan
                )
            record_coverage(data, snap, scope + " ", comparison=item.get("comparison"))
            results.append(item)
        if opts.additional or "error" in results[0]:
            data["targets"] = results
        else:
            data["inventory"] = results[0]["inventory"]
            if "comparison" in results[0]:
                data["comparison"] = results[0]["comparison"]
    if runtime:
        progress.check()
        if opts.mode == "verify" and (check := getattr(progress, "check_selection", None)):
            check()  # the AI setting may have changed while acquiring the inventory
        progress.stage = runtime.provider + " 解析"
        runtime.check_cancel = progress.check
        runtime.check_selection = getattr(progress, "check_selection", None)
        if opts.investigation:
            investigate(data, opts, runtime, repo, progress)
        else:
            if opts.instruction:
                enrich(data, runtime, intent(opts.instruction))
            else:
                enrich(data, runtime)
            if "summary" in intent(opts.instruction):
                from collections import Counter

                data["operation_summary"] = dict(
                    Counter(item["operation"] for item in data["inferred"])
                )
        record(data, runtime)
