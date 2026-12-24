"""Connection policy shared by CLI and Web. No filesystem, SDK or HTTP calls."""

import os
import re
from dataclasses import dataclass

ENVIRONMENTS = ("unified", "company", "personal")
NAMES = ("bedrock", "codex", "openai", "mock")
ACCOUNT = r"[0-9]{12}"
REGION = r"[a-z]{2}(-[a-z]+)+-[0-9]+"
MAX_API_CALLS = 1000


def environment(requested: str | None = None) -> str:
    locked = os.getenv("ARCHSCOPE_ENVIRONMENT")
    value = locked or requested or "unified"
    if value not in ENVIRONMENTS or (locked and requested and requested != locked):
        raise ValueError("environment")
    return value


def available(env: str) -> tuple[str, ...]:
    if env == "unified":
        return NAMES
    if env == "company":
        return ("bedrock", "mock")
    if env == "personal":
        return ("codex", "openai", "mock")
    raise ValueError("environment")


def provider_name(requested: str | None, env: str) -> str:
    allowed = available(env)
    if requested and requested not in allowed:
        raise ValueError("provider")
    return requested or ("" if env == "unified" else allowed[0])


def valid_profile(profile: str | None) -> bool:
    """Require a profile name, never an access key or an implicit SDK default."""
    return bool(
        profile
        and profile.strip() == profile
        and re.fullmatch(r"[\w. @+-]{1,128}", profile)
        and not re.fullmatch(r"(?:AKIA|ASIA)[A-Z0-9]{16}", profile)
    )


def valid_account(account: object) -> bool:
    return isinstance(account, str) and re.fullmatch(ACCOUNT, account) is not None


def valid_target(account: str, region: str, limit: int = MAX_API_CALLS) -> bool:
    return bool(
        valid_account(account) and re.fullmatch(REGION, region) and 1 <= limit <= MAX_API_CALLS
    )


@dataclass(frozen=True)
class BedrockDefaults:
    endpoint: str | None
    region: str | None
    model: str | None


def bedrock_defaults(env: str) -> BedrockDefaults:
    """Only legacy launches have defaults. Personal retains the AWS region alone."""
    if env == "unified":
        return BedrockDefaults(None, None, None)
    company = env == "company"
    return BedrockDefaults(
        endpoint=os.getenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME") if company else None,
        region=os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION"),
        model=os.getenv("BEDROCK_MODEL_ID") if company else None,
    )


def _bedrock_suffix(region: str) -> str:
    if not region or not re.fullmatch(REGION, region):
        raise ValueError("region")
    return "amazonaws.com.cn" if region.startswith("cn-") else "amazonaws.com"


def standard_bedrock_endpoint(region: str) -> str:
    return f"https://bedrock-runtime.{region}.{_bedrock_suffix(region)}"


def bedrock_endpoint(url: str | None, region: str) -> str | None:
    suffix = re.escape(_bedrock_suffix(region))
    if url is None:
        return None
    service = rf"bedrock-runtime\.{re.escape(region)}"
    pattern = rf"https://(?:vpce-[a-z0-9-]+\.{service}\.vpce|{service})\.{suffix}/?"
    if not url or not re.fullmatch(pattern, url):
        raise ValueError("invalid Bedrock Runtime endpoint")
    return url.rstrip("/")
