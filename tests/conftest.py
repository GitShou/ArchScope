"""Ordinary tests use synthetic AWS sessions. Never start an external login."""

from unittest.mock import Mock

import pytest


@pytest.fixture(autouse=True)
def profile_verification(monkeypatch):
    # Replace only the UI integration point. Direct CLI tests exercise the
    # actual state machine with a local, simulated subprocess.
    verify = Mock(return_value=False)
    monkeypatch.setattr("archscope.profile_check.verify_profile", verify)
    return verify


@pytest.fixture(params=["file", "bundle"])
def synthetic_git_remote(request):
    """Run identical assertions with file transport and a local, self-contained bundle."""
    def remote(repo, original_run, env, *, as_uri=False):
        if request.param == "file":
            return repo.as_uri() if as_uri else str(repo)
        # Rebuild after each commit so fetch exercises the same changes as clone.
        bundle = repo.parent / "fixture.bundle"
        original_run(
            ["git", "bundle", "create", str(bundle), "--all"], cwd=repo, env=env, check=True
        )
        return str(bundle)

    return remote
