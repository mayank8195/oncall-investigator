"""Recording an incident's answers and replaying them."""

import json

import pytest

from app import tools
from app.snapshot import Recorder, Snapshot
from app.source import SourceError
from app.tools import Investigation
from tests.fakes import ALERT, AS_OF, FakeSource

CALLS = [
    ("query_metric", {"metric": "outbound_latency_p95", "target": "payments"}),
    ("search_logs", {"service": "payments", "level": "error"}),
    ("find_traces", {"service": "payments", "min_seconds": 1}),
    ("get_trace", {"trace_id": "0521f9f6848fb42a7bfacf78821e112a"}),
    ("list_changes", {}),
]


def test_a_replay_gives_the_same_text_as_the_live_run(tmp_path):
    recorder = Recorder(FakeSource())
    live = [
        tools.run(Investigation(recorder, ALERT, AS_OF), name, arguments).text
        for name, arguments in CALLS
    ]
    recorder.save(
        tmp_path / "incident.json", ALERT, AS_OF, {"alertname": "HighLatency"}
    )

    snapshot = Snapshot(tmp_path / "incident.json")
    assert snapshot.anchor == ALERT
    assert snapshot.alert == {"alertname": "HighLatency"}
    replayed = [
        tools.run(Investigation(snapshot, ALERT, AS_OF), name, arguments).text
        for name, arguments in CALLS
    ]
    assert replayed == live


def test_a_question_the_live_run_didnt_ask_is_refused(tmp_path):
    recorder = Recorder(FakeSource())
    tools.run(
        Investigation(recorder, ALERT, AS_OF), "search_logs", {"service": "payments"}
    )
    recorder.save(tmp_path / "incident.json", ALERT, AS_OF, {})
    replay = Investigation(Snapshot(tmp_path / "incident.json"), ALERT, AS_OF)
    # Another service, and the same service over another window
    for arguments in (
        {"service": "orders"},
        {"service": "payments", "start_minutes": -20},
    ):
        outcome = tools.run(replay, "search_logs", arguments)
        assert outcome.error and "holds no answer" in outcome.text


def test_a_failure_is_replayed_as_a_failure(tmp_path):
    recorder = Recorder(FakeSource(fail=True))
    with pytest.raises(SourceError):
        recorder.changes(
            tools.ChangesInput().window(Investigation(recorder, ALERT, AS_OF))
        )
    recorder.save(tmp_path / "incident.json", ALERT, AS_OF, {})
    outcome = tools.run(
        Investigation(Snapshot(tmp_path / "incident.json"), ALERT, AS_OF),
        "list_changes",
        {},
    )
    assert outcome.error and "Loki did not answer" in outcome.text


def test_a_snapshot_in_another_format_is_refused(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(
        json.dumps({"format": 0, "anchor": ALERT.isoformat(), "alert": {}, "calls": []})
    )
    with pytest.raises(ValueError, match="format 0"):
        Snapshot(path)
