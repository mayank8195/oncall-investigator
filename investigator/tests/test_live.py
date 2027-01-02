"""The live source, against a fake Prometheus, Loki and Tempo (httpx's MockTransport)
and a change feed written to a temporary file."""

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.live import LINES_PER_REQUEST, TRACES_PER_SLICE, LiveSource
from app.source import LINES_PER_SLICE, TRACES_FOUND, SourceError, Window

ALERT = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)
NOW = ALERT + timedelta(minutes=2)


def source(handler, changes_file=Path("/nonexistent")):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return LiveSource(
        "http://prometheus:9090",
        "http://loki:3100",
        changes_file,
        "http://tempo:3200",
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


def test_every_line_splits_a_stretch_that_hits_the_limit():
    asked = []

    def handler(request):
        start, end = int(request.url.params["start"]), int(request.url.params["end"])
        asked.append((end - start) / 1e9)
        # Two lines a second, and the limit obeyed
        times = range(start, end, 500_000_000)[-LINES_PER_REQUEST:]
        values = [[str(time), f"line {time}"] for time in times]
        return httpx.Response(
            200,
            json={"data": {"result": [{"stream": PAYMENTS_ERROR, "values": values}]}},
        )

    lines = source(handler).every_line("payments", Window.around(ALERT, -5, 0))
    assert len(lines) == 600
    # Halved until a stretch holds fewer lines than the limit
    assert asked[:4] == [300, 150, 75, 37.5]
    assert asked.count(37.5) == 8


def test_a_full_request_of_stack_traces_stays_under_loki_s_limit():
    # Loki loses an answer over 4 MiB; its longest lines here are about 9 KB
    assert LINES_PER_REQUEST * 9_000 * 2 < 4 * 1024 * 1024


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


# Tempo


def tempo_search(*traces):
    asked = []

    def handler(request):
        asked.append(dict(request.url.params))
        return httpx.Response(200, json={"traces": list(traces)})

    return handler, asked


def found(trace_id, duration_ms, status="unset", minutes=-0.5):
    return {
        "traceID": trace_id,
        "rootServiceName": "gateway",
        "rootTraceName": "POST /orders/{order_id}/pay",
        "spanSets": [
            {
                "spans": [
                    {
                        "name": "POST /charges",
                        "startTimeUnixNano": str(
                            int((ALERT.timestamp() + minutes * 60) * 1e9)
                        ),
                        "durationNanos": str(duration_ms * 10**6),
                        "attributes": [
                            {"key": "status", "value": {"stringValue": status}}
                        ],
                    }
                ]
            }
        ],
    }


def test_searches_requests_the_service_handled():
    handler, asked = tempo_search()
    source(handler).find_traces("payments", Window.around(ALERT, -10, 0), 0.5, True)
    assert asked[0]["q"] == (
        '{resource.service.name="payments" && kind=server && duration >= 500ms'
        " && status=error} | select(name, status)"
    )


def test_search_results_come_slowest_first_with_full_ids():
    handler, _ = tempo_search(
        found("21f9f6848fb42a7bfacf78821e112a0", 80),
        found("b" * 32, 2400, status="error"),
    )
    matches = source(handler).find_traces(
        "payments", Window.around(ALERT, -10, 0), 0, False
    )
    assert [m.duration for m in matches] == [2.4, 0.08]
    assert matches[0].error and not matches[1].error
    # Tempo dropped the leading zero; the logs show all 32 characters
    assert matches[1].trace_id == "021f9f6848fb42a7bfacf78821e112a0"
    assert matches[0].root == "gateway: POST /orders/{order_id}/pay"


def test_a_search_keeps_the_latest_and_stops_when_it_has_enough():
    asked = []

    def handler(request):
        # Every second of the minute asked for, one request, longer the older
        start, end = int(request.url.params["start"]), int(request.url.params["end"])
        asked.append((start, end))
        seconds = [int(ALERT.timestamp()) - at for at in range(start, end)]
        return httpx.Response(
            200,
            json={
                "traces": [
                    found(f"{ago:032x}", ago, minutes=-ago / 60) for ago in seconds
                ]
            },
        )

    matches = source(handler).find_traces(
        "payments", Window.around(ALERT, -10, 0), 0, False
    )
    # The last minute held more than enough: nothing older was asked for
    assert asked == [(int(ALERT.timestamp()) - 60, int(ALERT.timestamp()))]
    assert len(matches) == TRACES_FOUND
    # The latest 50 started 1 to 50 s before the alert; slowest first
    assert [round(m.duration * 1000) for m in matches] == list(range(50, 0, -1))


def test_a_search_that_hit_tempo_s_limit_is_not_trusted():
    handler, _ = tempo_search(*[found("a" * 32, 80)] * TRACES_PER_SLICE)
    with pytest.raises(SourceError, match="too many requests"):
        source(handler).find_traces("payments", Window.around(ALERT, -10, 0), 0, False)


@pytest.mark.parametrize(
    "service, min_seconds",
    [
        ("mock-bank", 0),
        ('payments" || true || x="', 0),
        ("payments", -1),
        ("payments", 61),
    ],
)
def test_search_refuses_what_could_change_the_query(service, min_seconds):
    handler, asked = tempo_search()
    with pytest.raises(ValueError):
        source(handler).find_traces(
            service, Window.around(ALERT, -5, 0), min_seconds, False
        )
    assert asked == []


def b64(hex_id):
    return base64.b64encode(bytes.fromhex(hex_id)).decode()


def otlp_span(span_id, parent, name, start_ms, duration_ms, attributes=(), error=None):
    start = int((ALERT + timedelta(milliseconds=start_ms)).timestamp() * 1e9)
    raw = {
        "spanId": b64(span_id),
        "name": name,
        "startTimeUnixNano": str(start),
        "endTimeUnixNano": str(start + duration_ms * 10**6),
        "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attributes],
        "status": {},
    }
    if parent:
        raw["parentSpanId"] = b64(parent)
    if error:
        raw["status"] = {"code": "STATUS_CODE_ERROR"}
        raw["events"] = [
            {
                "name": "exception",
                "attributes": [
                    {"key": "exception.type", "value": {"stringValue": error[0]}},
                    {"key": "exception.message", "value": {"stringValue": error[1]}},
                ],
            }
        ]
    return raw


def resource(service, *spans):
    return {
        "resource": {
            "attributes": [{"key": "service.name", "value": {"stringValue": service}}]
        },
        "scopeSpans": [{"spans": list(spans)}],
    }


TRACE = {
    "trace": {
        "resourceSpans": [
            resource(
                "payments",
                otlp_span(
                    "00000000000000d1",
                    "",
                    "POST /charges",
                    0,
                    2450,
                    [
                        ("http.route", "/charges"),
                        ("thread.name", "http-nio-8080-exec-2"),
                    ],
                    error=(
                        "java.lang.ArithmeticException",
                        "Non-terminating decimal expansion",
                    ),
                ),
                otlp_span(
                    "00000000000000e1",
                    "00000000000000d1",
                    "SELECT payments.charges",
                    5,
                    2,
                    [("db.statement", "select " + "c1_0.id," * 100)],
                ),
            ),
            # The bank's own side: never shown (D78)
            resource(
                "mock-bank",
                otlp_span(
                    "00000000000000f1", "00000000000000d1", "POST /authorize", 10, 30
                ),
            ),
        ]
    }
}


def test_reads_a_trace_without_the_bank():
    asked = []

    def handler(request):
        asked.append(request.url.path)
        return httpx.Response(200, json=TRACE)

    spans = source(handler).trace("21f9f6848fb42a7bfacf78821e112a0")
    assert asked == ["/api/v2/traces/021f9f6848fb42a7bfacf78821e112a0"]
    assert [s.service for s in spans] == ["payments", "payments"]
    charge, select = spans
    assert (charge.span_id, select.parent_id) == (
        "00000000000000d1",
        "00000000000000d1",
    )
    assert (
        charge.error
        == "java.lang.ArithmeticException: Non-terminating decimal expansion"
    )
    assert charge.duration == pytest.approx(2.45)
    # Kept: what helps; dropped: what is the same on every request
    assert charge.attributes == {"http.route": "/charges"}
    assert len(select.attributes["db.statement"]) == 300


def test_an_unknown_trace_is_empty_and_a_bad_id_is_refused():
    def handler(request):
        return httpx.Response(404, text="trace not found")

    assert source(handler).trace("a" * 32) == []
    with pytest.raises(ValueError):
        source(handler).trace("../../api/search?q=x")
