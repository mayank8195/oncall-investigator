"""Real answers from the Messages API, recorded in the smoke test (D74), read
through the same code as live ones. CI replays them: no key, no cost.

recordings/tools_turn.json: a first step with thinking and four tool calls.
recordings/report_turn.json: a last step that submits the report.
Both were scanned for emails, card-like numbers, merchant IDs and keys
before being added; the model only ever saw redacted text."""

import json
from pathlib import Path

from anthropic.types import Message

from app.model import _turn
from app.report import Report
from app.tools import BY_NAME

RECORDINGS = Path(__file__).parent / "recordings"


def recorded(name: str):
    return _turn(
        Message.model_validate(json.loads((RECORDINGS / f"{name}.json").read_text())),
        1.0,
    )


def test_a_real_step_with_tool_calls_is_read_whole():
    turn = recorded("tools_turn")
    assert turn.stop == "tool_use"
    assert [call.name for call in turn.calls] == [
        "query_metric",
        "query_metric",
        "list_changes",
        "search_logs",
    ]
    assert turn.thinking  # the summary, since thinking is "summarized"
    usage = turn.usage
    assert (usage.input, usage.output, usage.cache_write, usage.thinking) == (
        4,
        468,
        6447,
        21,
    )


def test_the_model_calls_our_tools_with_input_they_accept():
    for call in recorded("tools_turn").calls:
        BY_NAME[call.name].input.model_validate(call.arguments)


def test_a_real_report_passes_our_check():
    turn = recorded("report_turn")
    (call,) = turn.calls
    assert call.name == "submit_report"
    report = Report.model_validate(call.arguments)
    assert report.status in ("identified", "inconclusive", "no_incident", "transient")
    assert turn.usage.cache_read == 15074
