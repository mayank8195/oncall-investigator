"""Costs from token counts, and investigations kept in SQLite."""

import pytest

from app.agent import investigate
from app.model import Usage
from app.prices import cost
from app.redaction import Redactor
from app.store import Store
from app.tools import Investigation
from tests.fakes import ALERT, AS_OF, FakeSource
from tests.test_agent import ALERT_TRIGGER, REPORT, Scripted, turn


def test_the_first_live_run_cost_about_half_a_cent():
    # Its token counts (MEASUREMENTS.md, 15 Dec 2026)
    usage = Usage(
        input=12, output=5095, cache_read=37_947, cache_write=14_032, thinking=512
    )
    assert cost("claude-haiku-5-5", usage) == pytest.approx(0.004682, abs=1e-6)


def test_cache_reads_are_a_tenth_and_writes_a_quarter_more():
    # Kept under 100K: a bigger prompt is billed at the long rate
    assert cost("claude-haiku-5-5", Usage(cache_read=50_000)) == pytest.approx(0.0005)
    assert cost("claude-haiku-5-5", Usage(cache_write=50_000)) == pytest.approx(0.00625)


def test_a_prompt_past_100k_is_billed_five_times_over():
    under = cost("claude-haiku-5-5", Usage(input=99_000, output=1000))
    over = cost("claude-haiku-5-5", Usage(input=101_000, output=1000))
    assert under == pytest.approx(0.0104)
    # 101,000 x $0.50 + 1,000 x $2.50, per million
    assert over == pytest.approx(0.053)


def test_an_unknown_model_is_an_error_not_free():
    with pytest.raises(KeyError):
        cost("a-new-model", Usage(input=1))


def test_an_investigation_is_kept_with_its_events_calls_and_cost(tmp_path):
    store = Store(tmp_path / "investigations.db")
    model = Scripted(
        [
            turn(("list_changes", {}), tokens=10_000),
            turn(("submit_report", REPORT), tokens=12_000),
        ]
    )
    model.name = "claude-haiku-5-5"
    investigation = store.start(
        ALERT_TRIGGER, ALERT, AS_OF, "anthropic", model.name, "live"
    )
    assert store.investigation(investigation)["status"] == "running"

    outcome = investigate(
        model,
        Investigation(FakeSource(), ALERT, AS_OF),
        ALERT_TRIGGER,
        Redactor(b"k"),
        store.recorder(investigation, model.name),
    )
    store.finish(
        investigation,
        outcome.ended,
        outcome.report.model_dump(),
        outcome.steps,
        outcome.seconds,
    )

    found = store.investigation(investigation)
    assert (found["status"], found["ended"], found["steps"]) == ("done", "report", 2)
    assert found["report"]["root_cause"]["owner"] == "bank-api"
    # 22,000 uncached input and 200 output tokens at Haiku 5.5's prices
    assert found["cost_usd"] == pytest.approx(0.0023)

    events = store.events(investigation)
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert (
        events[0]["kind"] == "investigation.started"
        and events[-1]["kind"] == "report.ready"
    )
    usage = next(event for event in events if event["kind"] == "usage")
    assert usage["data"]["cost_usd"] == pytest.approx(0.00105)

    # A page that reconnects after event 3 gets only what it missed
    assert [event["seq"] for event in store.events(investigation, after=3)] == list(
        range(4, len(events) + 1)
    )
    assert [found["id"] for found in store.investigations()] == [investigation]


def test_tool_calls_are_kept_with_their_arguments(tmp_path):
    store = Store(tmp_path / "investigations.db")
    model = Scripted(
        [
            turn(
                ("search_logs", {"service": "payments"}),
                ("search_logs", {"service": "mock-bank"}),
            ),
            turn(("submit_report", REPORT)),
        ]
    )
    model.name = "claude-haiku-5-5"
    investigation = store.start(
        ALERT_TRIGGER, ALERT, AS_OF, "anthropic", model.name, "live"
    )
    investigate(
        model,
        Investigation(FakeSource(), ALERT, AS_OF),
        ALERT_TRIGGER,
        Redactor(b"k"),
        store.recorder(investigation, model.name),
    )
    with store._connect() as db:
        rows = db.execute(
            "SELECT name, arguments, error FROM tool_calls ORDER BY call_id"
        ).fetchall()
        steps = db.execute(
            "SELECT step, stop FROM model_calls ORDER BY step"
        ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("search_logs", '{"service": "payments"}', 0),
        # Refused: the bank's logs are never offered
        ("search_logs", '{"service": "mock-bank"}', 1),
    ]
    assert [tuple(row) for row in steps] == [(1, "tool_use"), (2, "tool_use")]
