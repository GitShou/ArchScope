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
