"""Synthetic histories and local comparisons. No AWS account or project is needed."""

import json
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException

from archscope import cloud, history
from archscope.aws import compare, read_snapshot
from archscope.reconciliation import failed_target, record_coverage
from archscope.tf_static import DIAGNOSTIC_LIMIT, Analysis

KIND = "AWS::SQS::Queue"
REGION = "ap-northeast-1"


def test_old_history_distinguishes_no_record_from_no_diagnostics():
    missing = history.decode('{"nodes":{}}', 0)
    assert missing["diagnostics"] == []
    assert missing["metadata"]["diagnostics_recorded"] is False
    assert history.decode(history.encode(missing), 0)["metadata"]["diagnostics_recorded"] is False
    present = history.decode('{"nodes":{},"diagnostics":[]}', 0)
    assert present["metadata"].get("diagnostics_recorded", True)
    assert present["diagnostics"] == []


def test_invalid_diagnostic_rows_do_not_hide_valid_history_or_echo_bad_values():
    valid = [
        {"code": "FUTURE_CODE"},
        {
            "code": "UNRESOLVED_CONDITION",
            "entity_id": None,
            "source": {"template": "stack.yaml", "line": 9, "column": None, "path": "/x"},
        },
    ]
    invalid = [
        42,
        None,
        {},
        {"code": " "},
        {"code": ["PRIVATE"]},
        *[
            {"code": "X", k: {"PRIVATE": 1}}
            for k in (
                "severity",
                "repository",
                "file",
                "reason",
                "scope",
                "kind",
                "target",
                "entity_id",
                "source",
                "message",
                "title",
                "path",
            )
        ],
        {"code": "X", "source": {"template": "a", "line": True}},
        {"code": "X", "source": {"template": "a", "column": -3}},
        *[{"code": "X", "count": v} for v in (0, False, 3.5, 2**53)],
    ]
    raw = history.encode({"nodes": {}, "metadata": {}, "diagnostics": valid + invalid})
    decoded = history.decode(raw, 0)
    assert decoded["diagnostics"] == [
        *valid,
        {"code": "DIAGNOSTIC_INVALID", "severity": "warning", "count": len(invalid)},
    ]
    assert "PRIVATE" not in json.dumps(decoded)
    assert history.decode(history.encode(decoded), 0) == decoded


@pytest.mark.parametrize("value", [None, 0, "PRIVATE", {"code": "PRIVATE"}])
def test_non_list_diagnostics_are_invalid_not_an_empty_run(value):
    with pytest.raises(HTTPException) as exc:
        history.decode(json.dumps({"nodes": {}, "diagnostics": value}), 0)
    assert exc.value.status_code == 422
    assert "PRIVATE" not in str(exc.value)


def test_tf_overflow_records_one_counter_without_retaining_discarded_scopes():
    rows = []
    state = Analysis({}, {"diagnostics": rows})
    for i in range(DIAGNOSTIC_LIMIT):
        state.issue(str(i), "unknown_count")
    state.issue("0", "unknown_count")
    assert len(rows) == DIAGNOSTIC_LIMIT == 1024
    for i in range(7):
        state.issue(f"PRIVATE{i}", "invalid_index")
    state.issue("0", "unknown_count")
    assert len(rows) == DIAGNOSTIC_LIMIT + 1
    assert len(state.diagnostics) == DIAGNOSTIC_LIMIT
    assert "PRIVATE" not in json.dumps(rows)
    assert rows[-1] == {"code": "TF_DIAGNOSTICS_TRUNCATED", "severity": "warning", "count": 7}


def test_manual_missing_coverage_keeps_unknown_and_does_not_leak_ids(tmp_path):
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps({"items": [], "coverage": {}, "account": "PRIVATE"}))
    snap = read_snapshot(path)
    graph = {"nodes": {"A": {"type": KIND}, "B": {"type": KIND}}, "diagnostics": []}
    rows = compare(graph["nodes"], snap, {"A": "PRIVATE-A", "B": "PRIVATE-B"})
    record_coverage(graph, snap, comparison=rows)
    assert [r["status"] for r in rows] == ["unknown", "unknown"]
    assert len(graph["diagnostics"]) == 1
    assert len(graph["diagnostics"][0].pop("issue_key")) == 64
    assert graph["diagnostics"] == [
        {
            "code": "AWS_COVERAGE_MISSING",
            "severity": "warning",
            "count": 2,
            "scope": KIND,
            "kind": KIND,
            "reason": "unknown",
        }
    ]
    assert "PRIVATE" not in json.dumps(graph)


def test_coverage_does_not_count_plan_parent_or_definitive_outcomes():
    graph = {"nodes": {"N": {"type": KIND}}, "diagnostics": []}
    rows = [
        {
            "node": "N",
            "via": "plan_instances",
            "status": "unknown",
            "instances": [
                {"status": "unknown", "via": "plan", "id": "PRIVATE"},
                {"status": "unknown", "candidates": ["PRIVATE"]},
                {"status": "unknown", "via": None},
                {"status": "present"},
                {"status": "changed"},
                {"status": "not_found"},
            ],
        }
    ]
    record_coverage(graph, {"coverage": {KIND: "complete"}}, comparison=rows)
    assert [d["reason"] for d in graph["diagnostics"]] == ["unverified", "ambiguous", "unmapped"]
    assert all(d["count"] == 1 and d["code"] == "AWS_MATCH_UNKNOWN" for d in graph["diagnostics"])
    assert "PRIVATE" not in json.dumps(graph)


def test_coverage_reasons_and_target_are_scoped_to_each_inventory(monkeypatch):
    accounts = ["1" * 12, "2" * 12, "3" * 12]
    opts = cloud.Options(
        mode="verify",
        account=accounts[0],
        region=REGION,
        mapping={"n": "PRIVATE"},
        additional=[cloud.Target(account=a, region=REGION) for a in accounts[1:]],
    )
    graph = {"metadata": {}, "nodes": {"n": {"type": KIND}}, "diagnostics": []}
    monkeypatch.setattr(
        cloud,
        "collect",
        Mock(
            side_effect=[
                {"items": [], "coverage": {}},
                {
                    "items": [],
                    "coverage": {KIND: "ClientError"},
                    "failures": [{"type": KIND, "reason": "permission_denied", "api": "PRIVATE"}],
                },
                ValueError("account mismatch"),
            ]
        ),
    )
    cloud.execute(graph, opts, None, keep_partial=True)
    rows = graph["diagnostics"]
    assert [(r["target"], r["reason"]) for r in rows] == [
        (accounts[0] + "/" + REGION, "unknown"),
        (accounts[1] + "/" + REGION, "permission_denied"),
        (accounts[1] + "/" + REGION, "unmapped"),
        (accounts[2] + "/" + REGION, "account_mismatch"),
    ]
    assert rows[-1]["code"] == "AWS_TARGET_FAILED" and graph["metadata"]["partial"]
    assert "PRIVATE" not in json.dumps(rows)


def test_coverage_does_not_publish_stack_or_group_names_or_raw_errors():
    graph = {"diagnostics": []}
    snap = {
        "account": "1" * 12,
        "region": REGION,
        "coverage": {
            "stack:PRIVATE": "conflicting_items",
            "targets:arn:PRIVATE": "PRIVATE",
            "relations:" + KIND: "partial",
            KIND: "scope_mismatch",
            "AWS::S3::Bucket": "complete",
        },
    }
    record_coverage(graph, snap)
    rows = graph["diagnostics"]
    assert [row["reason"] for row in rows] == [
        "conflicting_items",
        "unknown",
        "partial",
        "scope_mismatch",
    ]
    assert all(row["target"] == "1" * 12 + "/" + REGION for row in rows)
    assert "PRIVATE" not in json.dumps(rows)


@pytest.mark.parametrize(
    ("keys", "reasons"),
    [
        (["A", "B"], ["permission_denied", "throttled"]),
        (["A", "B"], ["permission_denied"]),
        (["A"], ["permission_denied", "throttled"]),
    ],
)
def test_coverage_counts_each_stack_once_without_guessing_its_failure(keys, reasons):
    kind = "AWS::CloudFormation::Stack"
    graph = {"diagnostics": []}
    record_coverage(
        graph,
        {
            "coverage": {"stack:" + key: "partial" for key in keys},
            "failures": [{"type": kind, "reason": reason} for reason in reasons],
        },
    )
    assert graph["diagnostics"] == [
        {
            "severity": "warning",
            "code": "INCOMPLETE",
            "scope": kind,
            "kind": kind,
            "reason": "partial",
            "count": len(keys),
        }
    ]


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (TimeoutError("limit"), "api_limit"),
        (OSError("PRIVATE"), "connection"),
        (
            ClientError({"Error": {"Message": "PRIVATE", "Code": "Throttling"}}, "operation"),
            "throttled",
        ),
        (
            ClientError({"Error": {"Message": "PRIVATE", "Code": "AccessDenied"}}, "operation"),
            "permission_denied",
        ),
    ],
)
def test_failed_target_uses_safe_categories(exc, reason):
    row = failed_target("****1111/us-east-1", "scope", exc)
    assert row["reason"] == reason
    assert "PRIVATE" not in json.dumps(row)
