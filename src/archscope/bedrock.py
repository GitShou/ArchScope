"""Bedrock Runtime with optional AWS PrivateLink override."""

import json
import os
import sqlite3
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import NoCredentialsError

from .assist import assist
from .aws import ERRORS
from .bedrock_check import explain, https_check
from .connections import bedrock_defaults
from .connections import bedrock_endpoint as endpoint
from .limits import Usage, metered, prices, request_cost


class Runtime:
    """Explicitly sign SDK calls. An ambient Bedrock bearer token must not override a profile."""

    provider = "bedrock"
    metered = True

    def probe(self):
        session = boto3.Session(profile_name=self.profile, region_name=self.region)
        if not self.use_count_tokens:
            credentials = session.get_credentials()
            if credentials is None:
                raise NoCredentialsError()
            credentials.get_frozen_credentials()
            self.operation = "HTTPS"
            return "SDKで認証情報を取得しました。" + https_check(
                self.url, self.region, self.profile
            )
        self.operation = "CountTokens"
        api = session.client(
            "bedrock-runtime",
            endpoint_url=self.url,
            config=Config(
                signature_version="v4",
                auth_scheme_preference="sigv4",
                ignore_configured_endpoint_urls=True,
                retries={"total_max_attempts": 1},
                connect_timeout=5,
                read_timeout=12,
            ),
        )
        count = api.count_tokens(
            modelId=self.model,
            input={"converse": {"messages": [{"role": "user", "content": [{"text": "test"}]}]}},
        )["inputTokens"]
        if type(count) is not int or count < 0:
            raise TypeError("count")
        return "Bedrock Runtime の CountTokens に成功しました。推論は行っていません。"

    def __init__(self, args):
        self.region = args.bedrock_region
        self.url = endpoint(args.bedrock_endpoint, self.region)
        self.profile = args.bedrock_profile
        self.use_count_tokens = getattr(args, "bedrock_count_tokens", False)
        self.operation = "AWS認証"
        self.session = None
        self.model = args.bedrock_model
        if not self.model:
            raise ValueError("model")
        self.input_rate, self.output_rate, self.limit = prices(args)
        self.check_cancel = None
        self.calls = 0
        self.usage = Usage()

    def converse(self, *, modelId, messages, inferenceConfig, plan=False):
        if self.calls or modelId != self.model:
            raise ValueError("unexpected request")
        if self.check_cancel:
            self.check_cancel()
        session = self.session
        if session is None:
            session = boto3.Session(profile_name=self.profile, region_name=self.region)
        api = session.client(
            "bedrock-runtime",
            endpoint_url=self.url,
            config=Config(
                signature_version="v4",
                auth_scheme_preference="sigv4",
                ignore_configured_endpoint_urls=True,
                retries={"total_max_attempts": 1},
                connect_timeout=5,
                read_timeout=60,
            ),
        )
        if self.use_count_tokens:
            if self.check_cancel:
                self.check_cancel()
            self.operation = "CountTokens"
            self.calls += 1
            count = api.count_tokens(modelId=modelId, input={"converse": {"messages": messages}})[
                "inputTokens"
            ]
            if type(count) is not int or count < 0:
                raise ValueError("count")
        else:
            # Conservative reservation for our text-only prompts, not a tokenizer guarantee.
            count = len(json.dumps(messages, ensure_ascii=False).encode("utf-8")) + 512
        maximum = request_cost(self, count, inferenceConfig["maxTokens"])
        if self.check_cancel:
            self.check_cancel()
        self.operation = "Converse"
        return metered(
            self,
            maximum,
            lambda: api.converse(
                modelId=modelId, messages=messages, inferenceConfig=inferenceConfig
            ),
        )


def options(parser, *, env: str = "unified"):
    defaults = bedrock_defaults(env)
    parser.add_argument(
        "--bedrock-endpoint",
        default=defaults.endpoint,
        help="Explicit Bedrock Runtime HTTPS URL, or 'standard' for the selected region",
    )
    parser.add_argument("--bedrock-region", default=defaults.region)
    parser.add_argument("--bedrock-model", default=defaults.model)
    parser.add_argument("--bedrock-profile")
    parser.add_argument(
        "--bedrock-count-tokens",
        action="store_true",
        help="Require Bedrock CountTokens before inference instead of a local estimate",
    )
    parser.add_argument("--input-rate", help="USD per million input tokens")
    parser.add_argument("--output-rate", help="USD per million output tokens")
    parser.add_argument("--budget-usd", help="Maximum estimated inference cost for this run")


def enrich(result, runtime, intent=()):
    rows = result.pop("candidates")
    result["inferred"] = []
    try:
        cache_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ArchScope"
        cache_dir.mkdir(parents=True, exist_ok=True)
        result["inferred"], result["ai_usage"] = assist(
            rows,
            runtime.model,
            runtime.region,
            cache_dir / "assist.sqlite",
            client=runtime,
            namespace=[runtime.provider, runtime.url, runtime.profile],
            intent=intent,
        )
        result["ai_usage"]["api_attempts"] = runtime.calls
    except InterruptedError:
        raise
    except (
        *ERRORS,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        sqlite3.Error,
        RecursionError,
    ) as error:
        reason = type(error).__name__
        if isinstance(error, ValueError) and error.args in (
            ("settings changed",),
            ("registration changed",),
        ):
            reason = "設定が更新されたため推論を停止しました。現在の設定を確認してください。"
        elif runtime.provider == "bedrock":
            reason = explain(error, runtime.operation)
        elif runtime.provider == "openai" and isinstance(error, ValueError):
            if error.args == ("budget",):
                reason = "予算上限のため推論を停止しました。"
            elif error.args == ("credentials",):
                reason = "OpenAI API の認証情報を確認してください。"
        result["diagnostics"].append(
            {
                "severity": "warning",
                "code": runtime.provider.upper() + "_SKIPPED",
                "scope": reason,
            }
        )
        result["ai_usage"] = {"api_attempts": runtime.calls}
    runtime.usage.report(result["ai_usage"], metered=runtime.metered)
