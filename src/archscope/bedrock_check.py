"""Bedrock connection checks. Never expose SDK exception text or credentials."""

import socket
from contextlib import closing

import botocore.exceptions as aws
from botocore.awsrequest import AWSRequest
from botocore.httpsession import URLLib3Session
from botocore.session import Session
from botocore.utils import get_environ_proxies

from .connections import bedrock_endpoint as endpoint


def https_check(url, region, profile):
    # One unsigned request. Do not fetch credentials, follow redirects or retry.
    target = endpoint(url, region)
    if target is None:
        suffix = "amazonaws.com.cn" if region.startswith("cn-") else "amazonaws.com"
        target = endpoint(f"https://bedrock-runtime.{region}.{suffix}", region)
    ca = Session(profile=profile or None).get_config_variable("ca_bundle")
    proxies = get_environ_proxies(target)
    route = "プロキシ設定あり" if proxies.get("https") else "プロキシ指定なし"
    request = AWSRequest(method="HEAD", url=target + "/").prepare()
    with closing(URLLib3Session(verify=ca or True, proxies=proxies, timeout=(5, 12))) as http:
        status = http.send(request).status_code
    if status == 407 or status >= 500:
        raise ConnectionError(status)
    return (
        f"HTTPS応答あり（HTTP {status}、{route}）。署名なしのため403・404等もあり得ます。"
        "応答元がBedrockか、認証やモデルが使えるかは未確認です。"
    )


def explain(exc, operation):
    """Only display known error identifiers and bounded HTTP status numbers."""
    if isinstance(exc, ValueError) and exc.args == ("budget",):
        return "予算上限のため推論を停止しました。"
    if isinstance(exc, aws.ClientError):
        if exc.operation_name in {
            "AssumeRole",
            "AssumeRoleWithWebIdentity",
            "GetRoleCredentials",
            "CreateToken",
            "GetSessionToken",
        }:
            operation = "AWS認証 " + exc.operation_name
        code = exc.response.get("Error", {}).get("Code")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in {
            "ExpiredToken",
            "ExpiredTokenException",
            "InvalidClientTokenId",
            "UnrecognizedClientException",
            "InvalidSignatureException",
            "SignatureDoesNotMatch",
        }:
            return (
                f"{operation} [{code}] 認証期限、Bedrockプロファイル、PCの時刻を確認してください。"
            )
        if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedException"}:
            action = {"CountTokens": "bedrock:CountTokens", "Converse": "bedrock:InvokeModel"}.get(
                operation
            )
            if action:
                return f"{operation} [{code}] {action} の権限、モデルへのアクセス、VPCエンドポイントポリシーを確認してください。"
            return f"{operation} [{code}] 認証元のプロファイルとロールの権限を確認してください。"
        if code in {"ValidationException", "ResourceNotFoundException", "ModelNotReadyException"}:
            hint = "モデルIDとリージョンを確認してください。"
            if operation == "CountTokens":
                hint += "一部のモデル・推論プロファイルはRuntimeのCountTokensに非対応です。"
            return f"{operation} [{code}] {hint}"
        if code in {
            "ThrottlingException",
            "ServiceUnavailableException",
            "InternalServerException",
        }:
            return f"{operation} [{code}] 時間をおいて再試行してください。"
        if type(status) is int and 400 <= status <= 599:
            return (
                f"{operation} [HTTP {status}] 接続経路上のプロキシとAWS側の応答を確認してください。"
            )
        return f"{operation} [ClientError] AWS APIがエラーを返しました。"
    if isinstance(exc, aws.ProfileNotFound):
        return "AWS認証 [ProfileNotFound] Bedrockプロファイル名を確認してください。"
    if isinstance(exc, (aws.SSOError, aws.TokenRetrievalError, aws.LoginError)):
        return "AWS認証 [SSO] ログインを更新してください。SSO利用時は aws sso login --profile プロファイル名 を実行します。"
    if isinstance(
        exc, (aws.NoCredentialsError, aws.PartialCredentialsError, aws.CredentialRetrievalError)
    ):
        return "AWS認証 [Credentials] Bedrockプロファイルと認証期限を確認してください。空欄時は既定の認証情報を使います。"
    if isinstance(exc, aws.ProxyConnectionError):
        return (
            f"{operation} [Proxy] 社内プロキシの接続と、VPN宛てのプロキシ設定を確認してください。"
        )
    if isinstance(exc, aws.SSLError):
        return (
            f"{operation} [TLS] 証明書、RuntimeのDNS名、社内CAとAWS_CA_BUNDLEを確認してください。"
        )
    if isinstance(exc, (aws.ConnectTimeoutError, aws.ReadTimeoutError, TimeoutError)):
        return f"{operation} [Timeout] Client VPN、ルート、TCP 443、セキュリティグループを確認してください。"
    if isinstance(exc, aws.EndpointConnectionError):
        cause = exc
        for _ in range(6):
            if isinstance(cause, socket.gaierror):
                return f"{operation} [DNS] VPN接続中の名前解決とRuntimeのDNS名を確認してください。"
            cause = cause.__cause__ or cause.__context__
            if cause is None:
                break
        return f"{operation} [EndpointConnection] VPN・DNS・TCP 443と接続先を確認してください。"
    if isinstance(exc, ConnectionError) and exc.args and type(exc.args[0]) is int:
        return f"{operation} [HTTP {exc.args[0]}] プロキシまたは接続先がエラーを返しました。"
    if isinstance(exc, aws.ParamValidationError):
        return f"{operation} [ParamValidation] モデルIDと入力形式を確認してください。"
    return f"{operation} [SDK] AWS設定、接続先とSDKの応答形式を確認してください。"
