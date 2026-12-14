"""The live source, against a fake Prometheus (httpx's MockTransport)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.live import LiveSource
from app.source import SourceError, Window

ALERT = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)
NOW = ALERT + timedelta(minutes=2)


def source(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return LiveSource("http://prometheus:9090", client=client, now=lambda: NOW)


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
