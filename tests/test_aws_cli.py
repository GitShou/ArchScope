"""Simulated CLI I/O. Never execute the user's CLI or use their SSO cache."""

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from archscope import aws_cli as cli

ACCOUNT = "123456789012"
ARGS = ("company read", ACCOUNT, "ap-northeast-1")
OK = (0, json.dumps({"Account": ACCOUNT}).encode(), b"")
EXPIRED = (255, b"", b"Error when retrieving token from sso: Token has expired and refresh failed")
LOGIN = (0, b"", b"")


@pytest.fixture
def binary(monkeypatch, tmp_path):
    folder = tmp_path / "trusted tools"
    folder.mkdir()
    executable = folder / ("aws.exe" if os.name == "nt" else "aws")
    executable.touch(mode=0o700)
    monkeypatch.setattr(cli, "_directories", lambda: [folder])
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **kw: pytest.fail("real process launch attempted")
    )
    return executable


@pytest.fixture
def queue(monkeypatch, binary):
    def mocks(*items):
        replies = iter(items)
        calls = []

        def run(command, env, login, check):
            calls.append(command)
            assert command[0] == str(binary)
            assert command[command.index("--profile") + 1] == ARGS[0]
            assert "--no-cli-pager" in command and "--no-cli-auto-prompt" in command
            if login:
                assert command[1:3] == ["sso", "login"]
                assert "--region" not in command and "--no-browser" not in command
            else:
                assert command[1:3] == ["sts", "get-caller-identity"]
                assert command[command.index("--region") + 1] == ARGS[2]
                assert command[command.index("--output") + 1] == "json"
            return next(replies)

        monkeypatch.setattr(cli, "_run", run)
        return calls

    return mocks


def test_selects_only_explicit_profile_and_validates_account(queue):
    calls = queue(OK)
    assert cli.verify_profile(*ARGS) is False
    assert len(calls) == 1


@pytest.mark.parametrize(
    "stderr",
    [
        EXPIRED[2],
        b"Error loading SSO Token: Token for PRIVATE does not exist",
        b"Error loading SSO Token: Token for test-timeout does not exist",
        b"Error loading SSO Token: Token for https://accessdenied.awsapps.com/start does not exist",
        (
            b"The SSO session associated with this profile has expired or is otherwise invalid. "
            b"To refresh this SSO session run aws sso login with the corresponding profile."
        ),
    ],
)
def test_explicit_sso_failure_refreshes_once_and_checks_same_account(queue, stderr):
    stages = []
    calls = queue((255, b"", stderr), LOGIN, OK)
    assert cli.verify_profile(*ARGS, stage=stages.append) is True
    assert [c[1] for c in calls] == ["sts", "sso", "sts"]
    assert calls[0] == calls[2]
    assert len(stages) == 3 and "ブラウザー" in stages[1] and "再確認" in stages[2]
    assert "PRIVATE" not in str(stages)


@pytest.mark.parametrize(
    "failure,code",
    [
        ((0, b'{"Account":"999999999999"}', b""), "account_mismatch"),
        ((0, b'{"Account":123456789012}', b""), "invalid_response"),
        ((0, b"PRIVATE", b""), "invalid_response"),
        ((0, b"[]", b""), "invalid_response"),
        ((255, b"", b"The config profile (PRIVATE) could not be found"), "profile_not_found"),
        ((255, b"", b"Unable to locate credentials PRIVATE"), "sts_failed"),
        ((255, b"", b"ExpiredToken: security token has expired"), "sts_failed"),
        ((1, b"", b"Error loading SSO Token: Token for PRIVATE is invalid"), "sts_failed"),
        ((255, b"", b"AccessDeniedException: PRIVATE aws sso login"), "permission_denied"),
        ((255, b"", b"Could not connect to endpoint URL PRIVATE"), "connection"),
        ((255, b"", b"SSL validation failed for PRIVATE"), "connection"),
    ],
)
def test_non_sso_errors_never_trigger_login_or_disclose_output(queue, failure, code):
    calls = queue(failure)
    with pytest.raises(cli.ProfileError) as error:
        cli.verify_profile(*ARGS)
    assert len(calls) == 1
    assert error.value.code == code
    assert not any(s in str(error.value) for s in ("PRIVATE", ARGS[0], ACCOUNT, "999999999999"))


@pytest.mark.parametrize(
    "responses,code",
    [
        ([(255, b"", b"PRIVATE")], "sso_failed"),
        ([LOGIN, EXPIRED], "sso_required"),
        ([LOGIN, (0, b'{"Account":"999999999999"}', b"")], "account_mismatch"),
    ],
)
def test_unsuccessful_login_or_recheck_cannot_proceed(queue, responses, code):
    calls = queue(EXPIRED, *responses)
    with pytest.raises(cli.ProfileError) as error:
        cli.verify_profile(*ARGS)
    assert error.value.code == code and "PRIVATE" not in str(error.value)
    assert len(calls) == len(responses) + 1


@pytest.mark.parametrize(
    "profile,account,region",
    [
        ("", ACCOUNT, ARGS[2]),
        ("--debug", ACCOUNT, ARGS[2]),
        ("x & whoami", ACCOUNT, ARGS[2]),
        (ARGS[0], ACCOUNT, "--version"),
        (ARGS[0], "abc", ARGS[2]),
    ],
)
def test_invalid_settings_make_no_requests(queue, profile, account, region):
    calls = queue()
    with pytest.raises(cli.ProfileError) as error:
        cli.verify_profile(profile, account, region)
    assert error.value.code == "invalid_target" and not calls


def test_skip_ambient_directory_and_bundled_cli(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "portable"
    folder = tmp_path / "tools"
    for root in (bundle, folder):
        root.mkdir()
    for root in (tmp_path, bundle):
        (root / ("aws.exe" if os.name == "nt" else "aws")).touch(mode=0o700)
    monkeypatch.setattr(cli.sys, "_MEIPASS", str(bundle), raising=False)
    for key in ("ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(
        "PATH", os.pathsep.join(["", ".", "relative", str(tmp_path), str(bundle), str(folder)])
    )
    assert cli._directories() == [folder]
    with pytest.raises(cli.ProfileError) as error:
        cli._executable(cli._directories())
    assert error.value.code == "cli_not_found"


def test_exclude_portable_root_and_internal_paths(monkeypatch, tmp_path):
    root = tmp_path / "ArchScope"
    internal = root / "_internal"
    internal.mkdir(parents=True)
    monkeypatch.setattr(cli.sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setattr(cli.sys, "executable", str(root / "ArchScope.exe"))
    for key in ("ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.delenv(key, raising=False)
    folders = [root, internal, root / "data", internal / "bin"]
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, folders)))
    assert cli._directories() == []


def test_relative_cli_files_resolve_before_switching_to_binary_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "AWS_CA_BUNDLE"):
        monkeypatch.setenv(key, "team/settings")
        assert cli._environment([])[key] == str(tmp_path / "team" / "settings")


def test_subprocess_hides_window_and_does_not_pass_ambient_secrets(monkeypatch, binary):
    calls = []
    for key in (
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
        "AWS_ENDPOINT_URL",
        "OPENAI_API_KEY",
        "PYTHONPATH",
        "NODE_OPTIONS",
        "_PYI_ARCHIVE_FILE",
    ):
        monkeypatch.setenv(key, "PRIVATE")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kwargs: calls.append((cmd, kwargs)))
    for login in (False, True):
        cli._start([str(binary)], cli._environment([binary.parent]), login)
        cmd, opts = calls[-1]
        assert cmd == [str(binary)] and opts["cwd"] == binary.parent
        assert "PRIVATE" not in opts["env"].values()
        assert opts["env"]["AWS_IGNORE_CONFIGURED_ENDPOINT_URLS"] == "true"
        assert opts["stdin"] == subprocess.DEVNULL
        assert (
            opts["stdout"] == opts["stderr"] == (subprocess.DEVNULL if login else subprocess.PIPE)
        )
        assert opts["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        assert not opts.get("shell")


@pytest.mark.parametrize("cancel", [True, False])
def test_cancel_or_deadline_stops_subprocess_and_releases_lock(monkeypatch, binary, cancel):
    class Process:
        stopped = False
        returncode = None
        calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            assert self.stopped and self.returncode is not None

        def communicate(self, timeout):
            self.calls += 1
            raise subprocess.TimeoutExpired(["PRIVATE"], timeout)

        def poll(self):
            return self.returncode

        def kill(self):
            self.stopped = True

        def wait(self):
            self.returncode = 1

    child = Process()
    monkeypatch.setattr(cli, "_start", lambda *args: child)
    clock = iter([1.0, 2.0, 100.0])
    monkeypatch.setattr(cli, "monotonic", lambda: next(clock))

    def check():
        if child.calls and cancel:
            raise InterruptedError

    with pytest.raises(InterruptedError if cancel else cli.ProfileError) as error:
        cli.verify_profile(*ARGS, check=check)
    if not cancel:
        assert error.value.code == "timeout"
    assert child.stopped and not cli._verification.locked()


def test_parallel_checks_share_a_single_login(monkeypatch, binary):
    logging_in, waiting = Event(), Event()
    calls = []

    def run(command, *args):
        calls.append(command[1])
        if len(calls) == 1:
            return EXPIRED
        if command[1] == "sso":
            logging_in.set()
            assert waiting.wait(5)
            return LOGIN
        return OK

    monkeypatch.setattr(cli, "_run", run)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(cli.verify_profile, *ARGS)
        assert logging_in.wait(5)
        second = pool.submit(cli.verify_profile, *ARGS, stage=lambda _: waiting.set())
        assert first.result(timeout=5) is True
        assert second.result(timeout=5) is False
    assert calls == ["sts", "sso", "sts", "sts"]
