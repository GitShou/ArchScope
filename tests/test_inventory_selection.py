"""Mock inventory calls pin the last check before each SDK request."""

from unittest.mock import Mock, call

import pytest

from archscope import aws, projects
from archscope.cloud import Options
from archscope.investigate import Progress
from archscope.run_lifecycle import RunPlan, SelectionChanged

ACCOUNT = "1" * 12
KIND = "AWS::EC2::Instance"


@pytest.fixture
def session(monkeypatch):
    # Exercise the production pagination code with a single service.
    monkeypatch.setattr(aws, "SOURCES", {KIND: aws.SOURCES[KIND]})
    connection = Mock()
    client = connection.client.return_value
    client.get_caller_identity.return_value = {"Account": ACCOUNT}
    client.describe_instances.side_effect = [
        {"Reservations": [], "NextToken": "second"},
        {"Reservations": []},
    ]
    return connection


def saved_progress():
    settings = {"verify_on_run": True}
    revision = projects.settings_revision("sample", settings)
    request = Options(use_saved=True, verify_on_run=True, settings_revision=revision)
    plan = RunPlan("sample", request, Options(mode="verify"), None, False, [{"id": "one"}])
    progress = plan.progress({}, lambda: settings, lambda _: [{"id": "one"}])
    return progress, settings


@pytest.mark.parametrize("when", ["client", "identity", "page"])
def test_changed_selection_stops_the_next_inventory_request(session, when):
    progress, settings = saved_progress()
    client = session.client.return_value

    def change(value):
        def reply(*args, **kwargs):
            settings["verify_on_run"] = False
            return value

        return reply

    if when == "client":
        session.client.side_effect = change(client)
    elif when == "identity":
        client.get_caller_identity.side_effect = change({"Account": ACCOUNT})
    else:
        client.describe_instances.side_effect = change({"Reservations": [], "NextToken": "second"})
    with pytest.raises(SelectionChanged):
        aws.collect(ACCOUNT, "us-east-1", session=session, progress=progress)
    assert client.get_caller_identity.call_count == (0 if when == "client" else 1)
    assert client.describe_instances.call_count == (1 if when == "page" else 0)


@pytest.mark.parametrize("mode", ["saved", "progress_only", "none"])
def test_unchanged_selection_and_non_web_callers_can_fetch_both_pages(session, mode):
    progress = {"saved": saved_progress()[0], "progress_only": Progress(), "none": None}[mode]
    result = aws.collect(ACCOUNT, "us-east-1", session=session, progress=progress)
    assert result["calls"] == 3
    assert result["coverage"][KIND] == "complete"
    assert session.client.return_value.describe_instances.call_args_list == [
        call(),
        call(NextToken="second"),
    ]
