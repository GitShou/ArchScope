"""Check an explicitly selected CLI profile without forwarding CLI output."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from threading import Lock
from time import monotonic

from .connections import valid_account, valid_profile, valid_target

_MESSAGES = {
    "invalid_target": "AWS アカウント、リージョン、プロファイルを確認してください。",
    "cli_not_found": "AWS CLI v2 が見つかりません。インストール先と PATH を確認してください。",
    "cli_failed": "AWS CLI を実行できません。実行権限とバージョンを確認してください。",
    "profile_not_found": "指定した AWS CLI プロファイルが見つかりません。",
    "account_mismatch": "AWS アカウントがプロファイルの認証先と一致しません。",
    "permission_denied": "AWS の認証でアクセスが拒否されました。権限と割り当てを確認してください。",
    "connection": "AWS に接続できません。ネットワーク、プロキシ、証明書を確認してください。",
    "sts_failed": "AWS STS の確認に失敗しました。プロファイルの認証設定を確認してください。",
    "invalid_response": "AWS STS の応答からアカウントを確認できませんでした。",
    "sso_required": "SSO ログイン後も認証できません。プロファイルの SSO 設定を確認してください。",
    "sso_failed": "AWS SSO ログインを完了できませんでした。ブラウザーと設定を確認してください。",
    "timeout": "AWS 認証の待ち時間を超えました。ブラウザーや接続状況を確認してください。",
}


class ProfileError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(_MESSAGES[code])


# Profiles can share the same IAM Identity Center session. Serialize the
# initial check too, so a queued check sees the login that just completed.
_verification = Lock()
_STS_TIMEOUT = 30
_SSO_TIMEOUT = 300


def _directories() -> list[Path]:
    roots: list[Path] = []
    if os.name == "nt":
        for key, subpath in (
            ("ProgramFiles", "Amazon/AWSCLIV2"),
            ("LOCALAPPDATA", "Programs/Amazon/AWSCLIV2"),
        ):
            if parent := os.environ.get(key):
                roots.append(Path(parent) / subpath)
    roots.extend(Path(entry.strip('"')) for entry in os.get_exec_path())
    current = Path.cwd().resolve()
    internal = getattr(sys, "_MEIPASS", None)
    # Onedir exposes _internal as _MEIPASS, but its parent (containing the
    # launcher and writable data folder) is also part of the portable bundle.
    bundled = (Path(internal).resolve(), Path(sys.executable).resolve().parent) if internal else ()
    result: list[Path] = []
    for path in roots:
        if not path.is_absolute() or path.drive.startswith("\\\\"):
            continue
        try:
            directory = path.resolve()
        except (OSError, RuntimeError):
            continue
        if directory == current or any(directory.is_relative_to(root) for root in bundled):
            continue
        if directory not in result:
            result.append(directory)
    return result


def _executable(directories: list[Path]) -> Path:
    name = "aws.exe" if os.name == "nt" else "aws"
    for folder in directories:
        candidate = folder / name
        try:
            if not candidate.is_file() or not os.access(candidate, os.X_OK):
                continue
            binary = candidate.resolve(strict=True)
            if binary.parent == Path.cwd().resolve():
                continue
            if os.name == "nt" and (binary.suffix.lower() != ".exe" or binary != candidate):
                continue
            return binary
        except (OSError, RuntimeError):
            continue
    raise ProfileError("cli_not_found")


def _environment(directories: list[Path]) -> dict[str, str]:
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "SYSTEMDRIVE",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "LOCALAPPDATA",
        "APPDATA",
        "USERNAME",
        "USERPROFILE",
        "TEMP",
        "TMP",
        "HOME",
        "HOMEDRIVE",
        "HOMEPATH",
        "LANG",
        "LC_ALL",
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "AWS_CONFIG_FILE",
        "AWS_SHARED_CREDENTIALS_FILE",
        "AWS_CA_BUNDLE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    # The child runs from the CLI directory. Preserve explicit relative
    # paths so the CLI and SDK use the same files.
    for key in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "AWS_CA_BUNDLE"):
        if source := env.get(key):
            env[key] = os.path.abspath(os.path.expanduser(os.path.expandvars(source)))
    env.update(
        PATH=os.pathsep.join(map(str, directories)),
        AWS_IGNORE_CONFIGURED_ENDPOINT_URLS="true",
        AWS_EC2_METADATA_DISABLED="true",
        AWS_CLI_AUTO_PROMPT="off",
        AWS_PAGER="",
        AWS_MAX_ATTEMPTS="1",
    )
    return env


def _start(command: list[str], env: dict[str, str], login: bool) -> subprocess.Popen:
    # PyInstaller's DLL search directory is inherited by newly created
    # Windows processes. Restore it immediately after the launch, not after SSO.
    internal = getattr(sys, "_MEIPASS", None)
    set_directory = None
    if os.name == "nt" and internal:
        import ctypes

        set_directory = ctypes.windll.kernel32.SetDllDirectoryW
        if not set_directory(None):
            raise ProfileError("cli_failed")
    try:
        return subprocess.Popen(
            command,
            cwd=Path(command[0]).parent,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if login else subprocess.PIPE,
            stderr=subprocess.DEVNULL if login else subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    finally:
        if set_directory:
            set_directory(str(internal))


def _run(command: list[str], env: dict[str, str], login: bool, check) -> tuple[int, bytes, bytes]:
    check()
    deadline = monotonic() + (_SSO_TIMEOUT if login else _STS_TIMEOUT)
    with _start(command, env, login) as proc:
        try:
            while True:
                check()
                left = deadline - monotonic()
                if left <= 0:
                    raise ProfileError("timeout")
                try:
                    out, err = proc.communicate(timeout=min(left, 0.25))
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    check()
    return proc.returncode, out or b"", err or b""


def _failure(stderr: bytes) -> str:
    # Generic ExpiredToken, missing credentials and access failures are not
    # evidence of an expired Identity Center session.
    message = " ".join(stderr[:16384].decode("utf-8", "replace").lower().split())
    # The missing token's name or start URL can contain e.g. "timeout" or
    # "accessdenied". Recognize the whole CLI error before matching keywords.
    if re.search(r"error loading sso token: token for .+ does not exist$", message):
        return "sso_required"
    if "config profile" in message and "could not be found" in message:
        return "profile_not_found"
    if any(
        token in message
        for token in ("accessdenied", "access denied", "forbidden", "not authorized")
    ):
        return "permission_denied"
    if any(
        token in message
        for token in (
            "could not connect",
            "failed to connect",
            "timed out",
            "timeout",
            "ssl validation",
            "certificate verify",
        )
    ):
        return "connection"
    if (
        "the sso session associated with this profile has expired" in message
        or "error when retrieving token from sso: token has expired" in message
    ):
        return "sso_required"
    return "sts_failed"


def verify_profile(
    profile: str,
    account: str,
    region: str,
    *,
    check: Callable[[], None] | None = None,
    stage: Callable[[str], None] | None = None,
) -> bool:
    """Return True only after a successful interactive SSO refresh and STS recheck."""
    if (
        not isinstance(profile, str)
        or not valid_profile(profile)
        or profile.startswith("-")
        or not isinstance(region, str)
        or not valid_target(account, region)
    ):
        raise ProfileError("invalid_target")
    check_now = check or (lambda: None)
    announce = stage or (lambda _: None)
    check_now()
    if not _verification.acquire(blocking=False):
        announce("別の AWS 認証の完了を待っています")
        deadline = monotonic() + _SSO_TIMEOUT + 2 * _STS_TIMEOUT
        while not _verification.acquire(timeout=0.25):
            check_now()
            if monotonic() >= deadline:
                raise ProfileError("timeout")
    try:
        check_now()
        folders = _directories()
        binary = str(_executable(folders))
        env = _environment(folders)
        common = ["--profile", profile, "--no-cli-pager", "--no-cli-auto-prompt"]
        sts = [
            binary,
            "sts",
            "get-caller-identity",
            *common,
            "--region",
            region,
            "--query",
            "{Account:Account}",
            "--output",
            "json",
        ]
        announce("AWS STS でアカウントを確認中")
        status, out, err = _run(sts, env, False, check_now)
        refreshed = bool(status and _failure(err) == "sso_required")
        if refreshed:
            announce("ブラウザーで AWS SSO ログインを完了してください")
            status, _, _ = _run([binary, "sso", "login", *common], env, True, check_now)
            if status:
                raise ProfileError("sso_failed")
            announce("AWS STS でアカウントを再確認中")
            status, out, err = _run(sts, env, False, check_now)
        if status:
            raise ProfileError(_failure(err))
        result = json.loads(out)
        if not isinstance(result, dict) or not valid_account(result.get("Account")):
            raise ProfileError("invalid_response")
        if result["Account"] != account:
            raise ProfileError("account_mismatch")
        return refreshed
    except InterruptedError:
        raise
    except (ValueError, RecursionError):
        raise ProfileError("invalid_response") from None
    except FileNotFoundError:
        raise ProfileError("cli_not_found") from None
    except (OSError, subprocess.SubprocessError):
        raise ProfileError("cli_failed") from None
    finally:
        _verification.release()
