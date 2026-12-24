"""Bedrock Runtime with optional AWS PrivateLink override."""

import json
import os
import re
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import NoCredentialsError

from .assist import assist
from .aws import ERRORS
from .bedrock_check import explain, https_check
from .limits import Usage, metered


def endpoint(url, region):
    if not region or not re.fullmatch(r"[a-z]{2}(-[a-z]+)+-[0-9]+", region):
        raise ValueError("region")
    if url is None:
        return None
    suffix = r"amazonaws\.com\.cn" if region.startswith("cn-") else r"amazonaws\.com"
    service = rf"bedrock-runtime\.{re.escape(region)}"
    pattern = rf"https://(?:vpce-[a-z0-9-]+\.{service}\.vpce|{service})\.{suffix}/?"
    if not url or not re.fullmatch(pattern, url):
        raise ValueError("invalid Bedrock Runtime endpoint")
    return url.rstrip("/")


def prices(args):
    try:
        prices = [Decimal(str(v)) for v in (args.input_rate, args.output_rate, args.budget_usd)]
    except InvalidOperation as exc:
        raise ValueError("price") from exc
    if not all(p.is_finite() and 0 < p <= 1000000 for p in prices):
        raise ValueError("limits")
    return prices


class Runtime:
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
        if not isinstance(count, int):
            raise TypeError("count")
        return "Bedrock Runtime の CountTokens に成功しました。推論は行っていません。"

    def __init__(self, args):
        self.region = args.bedrock_region
        self.url = endpoint(args.bedrock_endpoint, self.region)
        self.profile = args.bedrock_profile
        self.use_count_tokens = getattr(args, "bedrock_count_tokens", False)
        self.operation = "AWS認証"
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
        session = boto3.Session(profile_name=self.profile, region_name=self.region)
        api = session.client(
            "bedrock-runtime",
            endpoint_url=self.url,
            config=Config(
                ignore_configured_endpoint_urls=True,
                retries={"total_max_attempts": 1},
                connect_timeout=5,
                read_timeout=60,
            ),
        )
        if self.use_count_tokens:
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
        maximum = (
            count * self.input_rate + inferenceConfig["maxTokens"] * self.output_rate
        ) / 1000000
        if maximum > self.limit:
            raise ValueError("budget")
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


def options(parser):
    parser.add_argument("--bedrock-endpoint", default=os.getenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME"))
    parser.add_argument(
        "--bedrock-region", default=os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    )
    parser.add_argument("--bedrock-model", default=os.getenv("BEDROCK_MODEL_ID"))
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
    except (*ERRORS, ValueError, TypeError, KeyError, IndexError, OSError, sqlite3.Error) as error:
        result["diagnostics"].append(
            {
                "severity": "warning",
                "code": runtime.provider.upper() + "_SKIPPED",
                "scope": explain(error, runtime.operation)
                if runtime.provider == "bedrock"
                else type(error).__name__,
            }
        )
        result["ai_usage"] = {"api_attempts": runtime.calls}
    runtime.usage.report(result["ai_usage"], metered=runtime.metered)
