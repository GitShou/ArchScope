"""AI policy and provider adapters. Only accept the already anonymised prompt."""

import http.client
import json
import os
import re
from decimal import Decimal

from .bedrock import Runtime
from .connections import NAMES, available, environment, provider_name, valid_profile
from .limits import Usage, check_dispatch, metered, prices, request_cost

# Retain the existing policy imports for callers of this module.
__all__ = [
    "NAMES",
    "Adapter",
    "api_request",
    "available",
    "environment",
    "openai_call",
    "record",
    "response_schema",
    "select",
]


def select(args, env):
    provider = provider_name(args.provider, env)
    if not provider:
        raise ValueError("provider")
    if provider == "bedrock":
        if env == "unified":
            if not valid_profile(args.bedrock_profile):
                raise ValueError("profile")
            if not args.bedrock_endpoint:
                raise ValueError("endpoint")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,2047}", args.bedrock_model or ""):
                raise ValueError("model")
        return Runtime(args)
    return Adapter(provider, args)


def response_schema(plan):
    proposal = {
        "type": "object",
        "additionalProperties": False,
        "required": ["from", "to", "operation", "evidence_ids"],
        "properties": {
            "from": {"type": "string"},
            "to": {"type": "string"},
            "operation": {"type": "string"},
            "evidence_ids": {"type": "array", "items": {"type": "string"}},
        },
    }
    props = {"proposals": {"type": "array", "items": proposal}}
    if plan:
        props["action"] = {"type": "string"}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": props,
        "required": list(props),
    }


def _openai_key() -> str:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise ValueError("credentials")
    return key


def api_request(path, body, timeout, *, key=None):
    key = key or _openai_key()
    conn = http.client.HTTPSConnection("api.openai.com", timeout=timeout)
    try:
        conn.request(
            "GET" if body is None else "POST",
            "/v1/" + path,
            body=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError("request")
        data = json.loads(res.read(2_000_000))
        if not isinstance(data, dict):
            raise TypeError("response")
        return data
    except http.client.HTTPException:
        raise ValueError("transport") from None
    finally:
        conn.close()


def openai_call(runtime, prompt, schema, maximum):
    if runtime.check_cancel:
        runtime.check_cancel()
    base = {
        "model": runtime.model,
        "input": prompt,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "analysis_result",
                "strict": True,
                "schema": schema,
            }
        },
    }
    key = _openai_key()
    check_dispatch(runtime)
    runtime.calls += 1
    count = api_request("responses/input_tokens", base, runtime.timeout, key=key)["input_tokens"]
    if type(count) is not int or count < 0:
        raise ValueError("tokens")
    reservation = request_cost(runtime, count, maximum)
    if runtime.check_cancel:
        runtime.check_cancel()
    reply = metered(
        runtime,
        reservation,
        lambda: api_request(
            "responses",
            {**base, "store": False, "max_output_tokens": maximum},
            runtime.timeout,
            key=key,
        ),
    )
    if reply["status"] != "completed":
        raise ValueError("incomplete")
    values = [
        p["text"]
        for item in reply["output"]
        if item["type"] == "message"
        for p in item["content"]
        if p["type"] == "output_text"
    ]
    if len(values) != 1:
        raise ValueError("response")
    return values[0], reply["usage"]


class Adapter:
    def __init__(self, provider, args):
        self.provider = provider
        self.model = {
            "mock": "offline",
            "codex": args.codex_model or "default",
            "openai": args.openai_model,
        }[provider]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", self.model):
            raise ValueError("model")
        self.region = provider
        self.profile = None
        self.url = {
            "codex": "Codex CLI · ChatGPT",
            "openai": "https://api.openai.com/v1",
            "mock": "オフライン",
        }[provider]
        self.timeout = args.ai_timeout
        if not 5 <= self.timeout <= 900:
            raise ValueError("timeout")
        self.metered = provider == "openai"
        self.input_rate, self.output_rate, self.limit = (
            prices(args) if self.metered else (Decimal(0), Decimal(0), Decimal(0))
        )
        self.calls = 0
        self.usage = Usage()
        self.check_cancel = None
        self.check_selection = None

    def probe(self):
        if self.provider == "codex":
            from .codex_cli import login

            login()
            return "Codex CLI の ChatGPT ログインを確認しました。推論は行っていません。"
        if self.provider == "openai":
            if api_request("models/" + self.model, None, self.timeout).get("id") != self.model:
                raise ValueError("model")
            return "OpenAI API でモデルを確認しました。推論は行っていません。"
        return "モックを利用できます。外部への通信はありません。"

    def converse(self, *, modelId, messages, inferenceConfig, plan=False):
        if modelId != self.model or self.calls:
            raise ValueError("request")
        prompt = messages[0]["content"][0]["text"]

        schema = response_schema(plan)
        if self.provider == "mock":
            # Exercise explicitly configured model changes without granting
            # mock access to AWS or manufacturing proposals in normal runs.
            action = "stop"
            if plan and getattr(self, "switch", None) and "\n" in prompt:
                menu = json.loads(prompt.rsplit("\n", 1)[1]).get("available", {})
                action = next((key for key in menu if key.startswith("e")), "stop")
            text = json.dumps({"action": action, "proposals": []} if plan else {"proposals": []})
            tokens = {"input_tokens": 0, "output_tokens": 0}
        elif self.provider == "openai":
            text, tokens = openai_call(self, prompt, schema, inferenceConfig["maxTokens"])
        else:
            from .codex_cli import infer

            text, tokens = infer(self, prompt, schema)
        if not self.metered:
            self.usage.add(tokens, self)
            if self.check_cancel:
                self.check_cancel()
        if not isinstance(text, str) or not all(
            type(tokens[k]) is int and tokens[k] >= 0 for k in ("input_tokens", "output_tokens")
        ):
            raise ValueError("usage")
        return {
            "output": {"message": {"content": [{"text": text}]}},
            "usage": {
                "inputTokens": tokens["input_tokens"],
                "outputTokens": tokens["output_tokens"],
            },
        }


def record(data, runtime):
    usage = data["ai_usage"]
    usage.update(
        provider=runtime.provider,
        model=runtime.model,
        mode=("private" if runtime.url and "vpce-" in runtime.url else "standard")
        if runtime.provider == "bedrock"
        else runtime.provider,
    )
    if runtime.provider == "bedrock":
        usage["input_estimation"] = "CountTokens" if runtime.use_count_tokens else "local"
