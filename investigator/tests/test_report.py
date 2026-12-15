"""The report: what the model must fill, and what our own check refuses."""

import pytest
from pydantic import ValidationError

from app.report import Report, schema


def report(**changes):
    base = {
        "status": "identified",
        "root_cause": {
            "owner": "bank-api",
            "failure_mode": "dependency_latency",
            "description": "The bank answers in about 2.4 s instead of 90 ms.",
        },
        "confidence": "high",
        "evidence": [
            {
                "kind": "metric",
                "source": "payments outbound_latency_p95 (bank-api)",
                "observation": "Rose from 90 ms to 2.4 s at 09:30:24.",
                "time_range": {"start": "09:25:00", "end": "09:35:00"},
            }
        ],
        "ruled_out": [
            {"hypothesis": "A deploy", "reason": "No deploy in the hour before."}
        ],
        "timeline": [{"time": "09:30:24", "event": "Calls to the bank slow down"}],
        "recommended_actions": ["Ask the bank about its latency."],
        "stakeholder_summary": "Card payments are slow because the bank is slow.",
    }
    base.update(changes)
    return base


def test_a_full_report_is_accepted():
    assert Report.model_validate(report()).root_cause.owner == "bank-api"


def test_an_identified_cause_needs_an_owner_and_evidence():
    unknown = report(
        root_cause={"owner": "unknown", "failure_mode": "other", "description": "?"}
    )
    with pytest.raises(ValidationError, match="owner other than 'unknown'"):
        Report.model_validate(unknown)
    with pytest.raises(ValidationError, match="at least one piece of evidence"):
        Report.model_validate(report(evidence=[]))


def test_no_incident_may_have_no_owner_and_no_evidence():
    quiet = report(
        status="no_incident",
        root_cause={
            "owner": "unknown",
            "failure_mode": "other",
            "description": "Nothing is wrong.",
        },
        evidence=[],
    )
    assert Report.model_validate(quiet).status == "no_incident"


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "fixed"},
        {"confidence": "certain"},
        {
            "root_cause": {
                "owner": "mock-bank",
                "failure_mode": "dependency_latency",
                "description": "x",
            }
        },
        {
            "root_cause": {
                "owner": "payments",
                "failure_mode": "too_slow",
                "description": "x",
            }
        },
        {"extra_field": "x"},
    ],
)
def test_anything_off_the_lists_is_refused(changes):
    with pytest.raises(ValidationError):
        Report.model_validate(report(**changes))


def test_the_schema_meets_strict_tool_use():
    # Every object: no fields beyond those named, and all of them required
    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for child in node.values():
                yield from objects(child)
        elif isinstance(node, list):
            for child in node:
                yield from objects(child)

    found = list(objects(schema()))
    assert len(found) == 6
    for node in found:
        assert node["additionalProperties"] is False
        assert set(node["required"]) == set(node["properties"])


def test_failure_modes_are_more_than_the_injected_ten():
    modes = schema()["$defs"]["RootCause"]["properties"]["failure_mode"]["enum"]
    assert len(modes) == 21 and "other" in modes
