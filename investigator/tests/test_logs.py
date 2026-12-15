"""Grouping log lines into patterns."""

from datetime import UTC, datetime, timedelta

from app.logs import group, template
from app.source import LogLine

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def line(message, level="info", seconds=0, exception="", logger="orders"):
    return LogLine(
        time=T0 + timedelta(seconds=seconds),
        level=level,
        logger=logger,
        message=message,
        version="1.0.0",
        trace_id="",
        exception_type=exception,
        exception_message="",
        stack="",
    )


def test_ids_amounts_and_quoted_values_are_masked():
    assert (
        template(
            "charge recorded: order_id=8133029 status=approved "
            "request_id=6d17dc0c67c34dd2be7cb45ed470a399 took 0.125 s"
        )
        == "charge recorded: order_id=<n> status=approved request_id=<id> took <n> s"
    )
    assert template(
        "input='user7@example.com' from 9f1c2e3a-1b2c-4d5e-8f90-123456789abc"
    ) == ("input=<value> from <id>")


def test_short_numbers_stay_because_they_are_facts():
    # Status and exit codes tell different stories
    assert template("payments answered 500") != template("payments answered 503")
    assert template("exited with code 137") == "exited with code 137"


def test_long_words_made_of_hex_letters_stay():
    # Long enough for the ID rule, but no digit: a word, not an ID
    assert template("deadbeefcafe added") == "deadbeefcafe added"


def test_lines_differing_only_in_ids_are_one_pattern():
    patterns = group(
        [
            line("charge recorded: order_id=8133029 status=approved", seconds=0),
            line("charge recorded: order_id=8133030 status=approved", seconds=30),
            line("charge recorded: order_id=8133031 status=declined", seconds=60),
        ]
    )
    approved = next(p for p in patterns if "approved" in p.template)
    assert approved.count == 2
    assert (approved.first, approved.last) == (T0, T0 + timedelta(seconds=30))
    assert approved.example.message.endswith("8133030 status=approved")


def test_the_same_text_at_another_level_or_exception_is_another_pattern():
    patterns = group(
        [
            line("request failed", level="warn"),
            line("request failed", level="error"),
            line(
                "request failed",
                level="error",
                exception="java.lang.ArithmeticException",
            ),
        ]
    )
    assert len(patterns) == 3


def test_most_severe_first_then_most_frequent():
    patterns = group(
        [line("started", seconds=i) for i in range(5)]
        + [line("slow answer", level="warn")]
        + [line("cache down", level="error", seconds=i) for i in range(2)]
        + [line("bad input", level="error")]
    )
    assert [p.template for p in patterns] == [
        "cache down",
        "bad input",
        "slow answer",
        "started",
    ]
