"""The tools: their definitions, their text, and how a call can fail."""

import json

import pytest

from app import tools
from app.metrics import CATALOG
from app.render import at, value
from app.tools import Investigation, run
from tests.fakes import ALERT, AS_OF, FakeSource


def investigate(source=None):
    return Investigation(source or FakeSource(), ALERT, AS_OF)


def test_every_definition_is_plain_json_with_a_schema():
    for tool in tools.TOOLS:
        definition = json.loads(json.dumps(tool.definition()))
        assert definition["input_schema"]["type"] == "object"
        assert definition["description"]
    assert [tool.name for tool in tools.TOOLS if tool.strict] == ["submit_report"]


def test_every_metric_is_offered_and_described():
    definition = tools.BY_NAME["query_metric"].definition()
    assert definition["input_schema"]["properties"]["metric"]["enum"] == list(CATALOG)
    for name in CATALOG:
        assert f"- {name} (" in definition["description"]


def test_times_are_utc_and_relative_to_the_alert():
    assert at(ALERT.replace(second=24), ALERT) == "09:30:24 (+0:24)"
    assert at(ALERT.replace(minute=27, second=45), ALERT) == "09:27:45 (-2:15)"


@pytest.mark.parametrize(
    "number, unit, shown",
    [
        (0.0979, "seconds", "98 ms"),
        (0.0042, "seconds", "4.2 ms"),
        (2.4251, "seconds", "2.43 s"),
        (0.0512, "ratio", "5.1%"),
        (268_435_456, "bytes", "268 MB"),
        (0.42, "cores", "0.42 cores"),
        (1233.4, "rows/s", "1,233 rows/s"),
    ],
)
def test_values_are_shown_as_a_person_would_write_them(number, unit, shown):
    assert value(number, unit) == shown


def test_query_metric_shows_the_change_and_when():
    outcome = run(
        investigate(),
        "query_metric",
        {"metric": "outbound_latency_p95", "target": "payments"},
    )
    assert not outcome.error
    assert "server_address=bank-api: typical" in outcome.text
    assert "changed at 09:30:00 (+0:00): 90 ms -> 2.40 s" in outcome.text


def test_query_metric_window_defaults_and_bounds():
    source = FakeSource()
    run(
        investigate(source),
        "query_metric",
        {"metric": "error_ratio", "target": "gateway"},
    )
    window = source.asked[0][2]
    assert (window.start - ALERT).total_seconds() == -30 * 60
    # Asked for 10 minutes after the alert; stops when the investigation started
    assert window.end == AS_OF
    outcome = run(
        investigate(),
        "query_metric",
        {"metric": "error_ratio", "target": "gateway", "start_minutes": -500},
    )
    assert outcome.error and "start_minutes" in outcome.text


def test_a_window_entirely_after_the_investigation_started_is_refused():
    source = FakeSource()
    outcome = run(
        investigate(source),
        "query_metric",
        {
            "metric": "error_ratio",
            "target": "gateway",
            "start_minutes": 6,
            "end_minutes": 10,
        },
    )
    assert outcome.error and "no data for it yet" in outcome.text
    assert source.asked == []


def test_search_logs_says_when_counts_come_from_a_sample():
    outcome = run(
        investigate(), "search_logs", {"service": "payments", "level": "error"}
    )
    text = outcome.text
    assert "412 lines; 2 of them fetched" in text
    assert "1. 2x error" in text
    assert "exception: java.net.SocketTimeoutException: Read timed out" in text
    assert "thrown at java.net.Socket.read(Socket.java:1)" in text
    assert "trace 0521f9f6848fb42a7bfacf78821e112a" in text


def test_find_traces_opens_the_slowest_and_says_where_the_time_went():
    source = FakeSource()
    text = run(
        investigate(source), "find_traces", {"service": "payments", "min_seconds": 1}
    ).text
    assert "1 found, slowest first" in text
    assert "payments: POST: 98% of the time" in text
    assert ("trace", "0521f9f6848fb42a7bfacf78821e112a") in source.asked


def test_get_trace_names_what_a_call_called_and_shows_sql():
    text = run(
        investigate(), "get_trace", {"trace_id": "0521f9f6848fb42a7bfacf78821e112a"}
    ).text
    assert "  payments: POST -> bank-api, 2.40 s" in text
    assert "sql: select c1_0.id from charges" in text


def test_list_changes_shows_deploy_settings_and_exit_codes():
    text = run(investigate(), "list_changes", {}).text
    assert (
        '09:25:00 (-5:00) orders deploy 1.0.1 -> 1.0.2 by asha.k: "Cache product lists longer"'
        in text
    )
    assert "settings CACHE_TTL_SECONDS: None -> 90; succeeded" in text
    assert "orders container exited, code 143" in text


@pytest.mark.parametrize(
    "name, arguments, says",
    [
        (
            "query_metric",
            {"metric": "error_ratio", "target": "mock-bank"},
            "refused: error_ratio is measured for",
        ),
        ("query_metric", {"metric": "made_up", "target": "orders"}, "metric:"),
        ("search_logs", {"service": "mock-bank"}, "service:"),
        (
            "search_logs",
            {"service": "orders", "start_minutes": 5, "end_minutes": -5},
            "start_minutes must be before",
        ),
        ("get_trace", {"trace_id": "../search"}, "trace_id:"),
        ("list_changes", {"since": -60}, "since:"),
        ("submit_report", {}, "no tool called 'submit_report' to run"),
        ("restart_service", {"service": "orders"}, "no tool called 'restart_service'"),
    ],
)
def test_a_bad_call_comes_back_as_an_error_the_model_can_read(name, arguments, says):
    outcome = run(investigate(), name, arguments)
    assert outcome.error
    assert says in outcome.text


def test_a_backend_that_fails_is_an_error_not_a_crash():
    outcome = run(
        investigate(FakeSource(fail=True)), "search_logs", {"service": "orders"}
    )
    assert outcome.error
    assert outcome.text.startswith(
        "The telemetry could not be read: Loki did not answer"
    )


def test_long_results_are_cut_with_a_note(monkeypatch):
    monkeypatch.setattr(tools, "MAX_CHARS", 100)
    outcome = run(investigate(), "search_logs", {"service": "payments"})
    assert len(outcome.text) < 250
    assert "[cut: the result was" in outcome.text
