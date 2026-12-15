"""Traces as a tree and as "where did the time go"."""

from datetime import UTC, datetime, timedelta

import pytest

from app.source import Span
from app.traces import breakdown, tree

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def span(span_id, parent, service, name, start_ms, duration_ms, error=""):
    return Span(
        span_id=span_id,
        parent_id=parent,
        service=service,
        name=name,
        start=T0 + timedelta(milliseconds=start_ms),
        duration=duration_ms / 1000,
        error=error,
        attributes={},
    )


# A payment waiting 2.4 s on the bank: gateway -> orders -> payments -> call to bank-api
SLOW_BANK = [
    span("a", "", "gateway", "POST /orders/{order_id}/pay", 0, 2500),
    span("b", "a", "orders", "POST /orders/{order_id}/pay", 10, 2480),
    span("c", "b", "orders", "SELECT orders", 15, 5),
    span("d", "b", "payments", "POST /charges", 30, 2450),
    span("e", "d", "payments", "POST", 40, 2400),  # the call to bank-api
]


def test_the_tree_follows_the_calls():
    assert [(depth, s.span_id) for depth, s in tree(SLOW_BANK)] == [
        (0, "a"),
        (1, "b"),
        (2, "c"),
        (2, "d"),
        (3, "e"),
    ]


def test_the_time_lands_on_the_step_that_took_it():
    steps = breakdown([SLOW_BANK])
    first = steps[0]
    assert (first.service, first.name) == ("payments", "POST")
    assert first.self_seconds == pytest.approx(2.4)
    assert first.share == pytest.approx(2.4 / 2.5)
    # The steps above it only waited
    gateway = next(step for step in steps if step.service == "gateway")
    assert gateway.self_seconds == pytest.approx(0.02)


def test_calls_made_in_parallel_count_once():
    spans = [
        span("a", "", "orders", "GET /products", 0, 100),
        span("b", "a", "orders", "GET", 10, 50),  # 10-60 ms
        span("c", "a", "orders", "SELECT products", 30, 50),  # 30-80 ms, overlaps b
    ]
    root = next(step for step in breakdown([spans]) if step.name == "GET /products")
    # Covered 10-80 ms: 70 ms; the root's own time is the other 30 ms
    assert root.self_seconds == pytest.approx(0.03)


def test_a_child_running_past_its_parent_doesnt_make_negative_time():
    spans = [
        span("a", "", "orders", "x", 0, 100),
        span("b", "a", "orders", "y", 50, 200),
    ]
    assert all(step.self_seconds >= 0 for step in breakdown([spans]))


def test_steps_add_up_over_several_requests():
    spans_2 = [
        span("f", "", "gateway", "POST /orders/{order_id}/pay", 0, 100, error="error"),
        span(
            "g",
            "f",
            "payments",
            "POST",
            10,
            80,
            error="java.net.SocketTimeoutException",
        ),
    ]
    call = next(step for step in breakdown([SLOW_BANK, spans_2]) if step.name == "POST")
    assert (call.count, call.errors) == (2, 1)
    assert call.longest == pytest.approx(2.4)


def test_a_step_whose_parent_is_missing_starts_its_own_branch():
    # The bank's steps are hidden; a parent may also not have arrived yet
    spans = [span("x", "gone", "payments", "POST /charges", 0, 50)]
    assert [s.span_id for _, s in tree(spans)] == ["x"]
    assert breakdown([spans])[0].share == pytest.approx(1.0)
