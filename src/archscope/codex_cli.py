"""Run the installed CLI in an empty worktree. No project files, keys or shell."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .limits import check_dispatch


class MissingCLI(ValueError):
    pass


class LoginRequired(ValueError):
    pass


class CLIExecutionFailed(ValueError):
    pass


class InvalidCLIResponse(ValueError):
    pass


def desktop_packages():
    if sys.platform != "win32":
        return
    import winreg

    key = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as packages:
            for i in range(winreg.QueryInfoKey(packages)[0]):
                yield winreg.EnumKey(packages, i)
    except OSError:
        return


def desktop_cli():
    # Never execute arbitrary paths stored in user registry values.
    root = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles", ""))
    if not root.is_absolute():
        return None
    versions = []
    for package in desktop_packages():
        match = re.fullmatch(
            r"OpenAI\.Codex_(\d+\.\d+\.\d+\.\d+)_(x64|arm64|x86)__2p2nqsd0c76g0", package
        )
        if match:
            versions.append((tuple(map(int, match[1].split("."))), package))
    for _, package in sorted(versions, reverse=True):
        candidate = root / "WindowsApps" / package / "app" / "resources" / "codex.exe"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def executable():
    name = "codex.exe" if os.name == "nt" else "codex"
    for entry in os.get_exec_path():
        folder = Path(entry.strip('"'))
        if folder.is_absolute():
            candidate = folder / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    bundled = desktop_cli()
    if bundled:
        return bundled
    raise MissingCLI("codex installation")


def child_env():
    allowed = {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "USERPROFILE",
        "USERNAME",
        "HOMEDRIVE",
        "HOMEPATH",
        "LOCALAPPDATA",
        "APPDATA",
        "PROGRAMDATA",
        "TEMP",
        "TMP",
        "HOME",
        "LANG",
        "LC_ALL",
        "CODEX_HOME",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def login():
    with TemporaryDirectory(prefix="archscope-login-") as folder:
        binary = executable()
        try:
            p = subprocess.run(
                [binary, "login", "status"],
                cwd=folder,
                env=child_env(),
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError from None
        if (
            p.returncode
            or b"logged in using chatgpt" not in (p.stdout + b"\n" + p.stderr).lower().splitlines()
        ):
            raise LoginRequired("codex login")
        return binary


def infer(runtime, prompt, schema):
    check_dispatch(runtime)
    end = monotonic() + runtime.timeout
    binary = login()
    with TemporaryDirectory(prefix="archscope-task-") as folder:
        root = Path(folder)
        (root / "schema.json").write_text(json.dumps(schema), encoding="utf8")
        cmd = [
            binary,
            "--ask-for-approval",
            "never",
            "exec",
            "--sandbox",
            "read-only",
            "--ignore-user-config",
            "--ignore-rules",
            "--web-search",
            "disabled",
            "--no-subagents",
            "--disable",
            "hooks",
            "--disable",
            "shell_tool",
            "--disable",
            "unified_exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--json",
            "--output-schema",
            "schema.json",
            "--output-last-message",
            "result.json",
        ]
        if runtime.model != "default":
            cmd.extend(["--model", runtime.model])
        cmd.append("-")
        raw = ("Use only the following input. Do not call tools or read files. " + prompt).encode()
        check_dispatch(runtime)
        with subprocess.Popen(
            cmd,
            cwd=root,
            env=child_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            try:
                # The child may take time to start. No prompt has crossed stdin yet.
                check_dispatch(runtime)
                runtime.calls += 1
                runtime.usage.unknown = True
                while True:
                    if runtime.check_cancel:
                        runtime.check_cancel()
                    if monotonic() >= end:
                        raise TimeoutError
                    try:
                        out, _ = proc.communicate(input=raw, timeout=0.4)
                        break
                    except subprocess.TimeoutExpired:
                        raw = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
        result = root / "result.json"
        if proc.returncode:
            raise CLIExecutionFailed("codex execution")
        if not result.is_file() or result.stat().st_size > 128000:
            raise InvalidCLIResponse("codex result")
        events = [json.loads(line) for line in out.splitlines() if line.strip()]
        usage = [
            event["usage"]
            for event in events
            if isinstance(event, dict) and event.get("type") == "turn.completed"
        ]
        if len(usage) != 1:
            raise InvalidCLIResponse("codex usage")
        return result.read_text(encoding="utf-8-sig"), usage[0]
