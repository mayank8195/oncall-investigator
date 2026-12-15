"""The live source, against a fake Prometheus and Loki (httpx's MockTransport)
and a change feed written to a temporary file."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.live import LINES_PER_SLICE, LiveSource
from app.source import SourceError, Window

ALERT = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)
NOW = ALERT + timedelta(minutes=2)


def source(handler, changes_file=Path("/nonexistent")):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return LiveSource(
        "http://prometheus:9090",
        "http://loki:3100",
        changes_file,
        client=client,
        now=lambda: NOW,
    )


def matrix(*results):
    return httpx.Response(
        200,
        json={
            "status": "success",
            "data": {"resultType": "matrix", "result": list(results)},
        },
    )


def test_asks_for_the_window_one_point_every_15_seconds():
    asked = {}

    def handler(request):
        asked.update(request.url.params)
        return matrix()

    source(handler).metric("up", Window.around(ALERT, -30, -10))
    assert asked["query"] == "up"
    assert float(asked["start"]) == (ALERT - timedelta(minutes=30)).timestamp()
    assert float(asked["end"]) == (ALERT - timedelta(minutes=10)).timestamp()
    assert asked["step"] == "15.0"


def test_never_asks_past_now():
    asked = {}

    def handler(request):
        asked.update(request.url.params)
        return matrix()

    source(handler).metric("up", Window.around(ALERT, -5, 10))
    assert float(asked["end"]) == NOW.timestamp()


def test_a_window_entirely_in_the_future_has_no_data():
    def handler(request):
        raise AssertionError("Prometheus should not be asked")

    assert source(handler).metric("up", Window.around(ALERT, 5, 10)) == []


def test_reads_points_and_labels_in_a_fixed_order():
    t = ALERT.timestamp()
    answer = matrix(
        {"metric": {"http_route": "/products"}, "values": [[t, "0.02"]]},
        {"metric": {"http_route": "/orders"}, "values": [[t, "NaN"], [t + 15, "0.5"]]},
    )
    series = source(lambda request: answer).metric("q", Window.around(ALERT, -1, 0))
    assert [one.labels["http_route"] for one in series] == ["/orders", "/products"]
    assert series[0].points[1] == (ALERT + timedelta(seconds=15), 0.5)
    assert str(series[0].points[0][1]) == "nan"


def test_a_prometheus_error_is_a_source_error_with_its_reason():
    def handler(request):
        return httpx.Response(
            400, content=json.dumps({"error": "parse error at char 3"})
        )

    with pytest.raises(SourceError, match="400: parse error at char 3"):
        source(handler).metric("up{", Window.around(ALERT, -5, 0))


def test_an_unreachable_prometheus_is_a_source_error():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    with pytest.raises(SourceError, match="did not answer"):
        source(handler).metric("up", Window.around(ALERT, -5, 0))


def test_a_window_needs_a_time_zone_and_an_order():
    with pytest.raises(ValueError, match="time zone"):
        Window.around(datetime(2026, 12, 11, 9, 30), -5, 0)  # noqa: DTZ001 (on purpose)
    with pytest.raises(ValueError, match="start before it ends"):
        Window.around(ALERT, 0, -5)


# Loki

PAYMENTS_ERROR = {
    "service_name": "payments",
    "detected_level": "SEVERE",  # Java's own logging: not "error"
    "severity_number": "17",
    "scope_name": "org.apache.catalina.core.ContainerBase",
    "service_version": "1.3.0",
    "trace_id": "ea9627622046624a68d912a7ea41ca4c",
    "exception_type": "java.lang.ArithmeticException",
    "exception_message": "Non-terminating decimal expansion",
    "exception_stacktrace": "java.lang.ArithmeticException: Non-terminating\n"
    + "".join(f"\tat frame{i}\n" for i in range(20)),
}


def loki(lines_by_request, total):
    """A fake Loki: each line request gets the next batch; the count query gets `total`."""
    asked = []

    def handler(request):
        asked.append(dict(request.url.params))
        if request.url.path.endswith("/query"):
            result = [{"metric": {}, "value": [0, str(total)]}] if total else []
            return httpx.Response(200, json={"data": {"result": result}})
        values = lines_by_request.pop(0) if lines_by_request else []
        return httpx.Response(
            200,
            json={"data": {"result": [{"stream": PAYMENTS_ERROR, "values": values}]}},
        )

    return handler, asked


def at(minutes, message="Servlet.service() threw exception"):
    return [str(int((ALERT + timedelta(minutes=minutes)).timestamp() * 1e9)), message]


def test_reads_a_window_in_five_minute_slices_up_to_now():
    handler, asked = loki([], 0)
    source(handler).logs("payments", Window.around(ALERT, -10, 10), "warn", "")
    slices = [request for request in asked if "limit" in request]
    # 09:20 to now (09:32): 09:20, 09:25, 09:30
    assert [int(request["start"]) for request in slices] == [
        int((ALERT + timedelta(minutes=m)).timestamp() * 1e9) for m in (-10, -5, 0)
    ]
    assert int(slices[-1]["end"]) == int(NOW.timestamp() * 1e9)
    assert all(int(request["limit"]) == LINES_PER_SLICE for request in slices)


def test_filters_by_severity_number_not_by_level_name():
    handler, asked = loki([], 0)
    source(handler).logs("payments", Window.around(ALERT, -5, 0), "warn", "")
    assert asked[0]["query"] == '{service_name="payments"} | severity_number >= 13'


def test_text_from_the_model_is_taken_literally():
    handler, asked = loki([], 0)
    source(handler).logs(
        "payments", Window.around(ALERT, -5, 0), "info", 'Servlet.service() "x"'
    )
    assert asked[0]["query"].endswith(r'|~ `(?i)Servlet\.service\(\) "x"`')


@pytest.mark.parametrize(
    "service, level, contains",
    [
        ("mock-bank", "warn", ""),  # the bank is another company's (D78)
        ('payments"} or {service_name=~".+', "warn", ""),
        ("payments", "severe", ""),
        ("payments", "warn", "`) or {x=~`.+"),
        ("payments", "warn", "x" * 201),
    ],
)
def test_refuses_what_could_change_the_query(service, level, contains):
    handler, asked = loki([], 0)
    with pytest.raises(ValueError):
        source(handler).logs(service, Window.around(ALERT, -5, 0), level, contains)
    assert asked == []


def test_reads_the_fields_that_matter_and_the_exact_total():
    handler, _ = loki([[at(-4)], [at(-2), at(-1)]], total=512)
    logs = source(handler).logs("payments", Window.around(ALERT, -10, 0), "warn", "")
    first = logs.lines[0]
    assert first.level == "error"
    assert first.time == ALERT - timedelta(minutes=4)
    assert (first.exception_type, first.version) == (
        "java.lang.ArithmeticException",
        "1.3.0",
    )
    assert first.trace_id == "ea9627622046624a68d912a7ea41ca4c"
    # The exception and the first six frames
    assert first.stack.count("\n") == 6
    assert logs.total == 512
    assert [line.time for line in logs.lines] == sorted(
        line.time for line in logs.lines
    )


def test_a_line_on_the_edge_of_two_slices_counts_once():
    handler, _ = loki([[at(-5)], [at(-5)]], total=1)
    logs = source(handler).logs("payments", Window.around(ALERT, -10, 0), "warn", "")
    assert len(logs.lines) == 1


def test_a_loki_error_is_a_source_error():
    def handler(request):
        return httpx.Response(400, text="parse error : syntax error")

    with pytest.raises(SourceError, match="Loki answered 400: parse error"):
        source(handler).logs("payments", Window.around(ALERT, -5, 0), "warn", "")


# The change feed


def test_reads_the_system_s_changes_in_the_window(tmp_path):
    feed = tmp_path / "changes.jsonl"
    entries = [
        # Written after the container events it caused: the file is not in order
        {
            "time": "2026-12-11T09:25:00.000Z",
            "kind": "deploy",
            "service": "payments",
            "version": "1.3.0",
            "previous_version": "1.2.1",
            "author": "divya.r",
            "changes": {"INSTALMENT_OFFER_ROLLOUT_PERCENT": {"from": None, "to": "53"}},
            "message": "Show the instalment offer",
            "result": "succeeded",
            "duration_seconds": 11.2,
        },
        {
            "time": "2026-12-11T09:24:55.000Z",
            "kind": "container",
            "action": "die",
            "service": "payments",
            "container": "oncall-investigator-payments-1",
            "image": "oncall-investigator-payments",
            "exit_code": 143,
        },
        {
            "time": "2026-12-11T09:26:00.000Z",
            "kind": "container",
            "action": "oom",
            "service": "orders",
            "container": "x",
            "image": "y",
        },
        {
            "time": "2026-12-11T09:26:00.000Z",
            "kind": "container",
            "action": "start",
            "service": "mock-bank",
            "container": "x",
            "image": "y",
            "restart_count": 1,
        },
        {
            "time": "2026-12-11T09:26:00.000Z",
            "kind": "container",
            "action": "start",
            "service": "loki",
            "container": "x",
            "image": "y",
            "restart_count": 0,
        },
        {
            "time": "2026-12-11T08:00:00.000Z",
            "kind": "container",
            "action": "start",
            "service": "orders",
            "container": "x",
            "image": "y",
            "restart_count": 0,
        },
    ]
    feed.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    changes = source(lambda request: None, feed).changes(Window.around(ALERT, -10, 0))
    assert [(c.service, c.kind) for c in changes] == [
        ("payments", "exit"),
        ("payments", "deploy"),
        ("orders", "oom"),
    ]
    assert changes[0].details == {"exit_code": 143}
    assert changes[1].details["changes"] == {
        "INSTALMENT_OFFER_ROLLOUT_PERCENT": {"from": None, "to": "53"}
    }
    assert "duration_seconds" not in changes[1].details


def test_no_change_feed_yet_means_no_changes():
    assert source(lambda request: None).changes(Window.around(ALERT, -10, 0)) == []
