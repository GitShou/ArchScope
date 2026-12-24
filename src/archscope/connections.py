"""Connection policy shared by CLI and Web. No filesystem, SDK or HTTP calls."""

import os
import re
from dataclasses import dataclass

ENVIRONMENTS = ("company", "personal")
NAMES = ("bedrock", "codex", "openai", "mock")
ACCOUNT = r"[0-9]{12}"
REGION = r"[a-z]{2}(-[a-z]+)+-[0-9]+"
MAX_API_CALLS = 1000


def environment(requested: str | None = None) -> str:
    locked = os.getenv("ARCHSCOPE_ENVIRONMENT")
    value = locked or requested or "company"
    if value not in ENVIRONMENTS or (locked and requested and requested != locked):
        raise ValueError("environment")
    return value


def available(env: str) -> tuple[str, ...]:
    return ("codex", "openai", "mock") if env == "personal" else ("bedrock", "mock")


def provider_name(requested: str | None, env: str) -> str:
    allowed = available(env)
    if requested and requested not in allowed:
        raise ValueError("provider")
    return requested or allowed[0]


def valid_target(account: str, region: str, limit: int = MAX_API_CALLS) -> bool:
    return bool(
        re.fullmatch(ACCOUNT, account)
        and re.fullmatch(REGION, region)
        and 1 <= limit <= MAX_API_CALLS
    )


@dataclass(frozen=True)
class BedrockDefaults:
    endpoint: str | None
    region: str | None
    model: str | None


def bedrock_defaults() -> BedrockDefaults:
    """Read at request/argument parsing time. Only the Web UI supplies a fallback region."""
    return BedrockDefaults(
        endpoint=os.getenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME"),
        region=os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION"),
        model=os.getenv("BEDROCK_MODEL_ID"),
    )


def bedrock_endpoint(url: str | None, region: str) -> str | None:
    if not region or not re.fullmatch(REGION, region):
        raise ValueError("region")
    if url is None:
        return None
    suffix = r"amazonaws\.com\.cn" if region.startswith("cn-") else r"amazonaws\.com"
    service = rf"bedrock-runtime\.{re.escape(region)}"
    pattern = rf"https://(?:vpce-[a-z0-9-]+\.{service}\.vpce|{service})\.{suffix}/?"
    if not url or not re.fullmatch(pattern, url):
        raise ValueError("invalid Bedrock Runtime endpoint")
    return url.rstrip("/")
