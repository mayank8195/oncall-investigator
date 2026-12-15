"""The Anthropic model, against a fake Messages API at the HTTP level: what is
sent (caching, thinking, strict report, redaction) and how answers are read.

The SDK is built on httpx2, so the fake transport comes from httpx2."""

import json

import anthropic
import httpx2

from app.agent import investigate
from app.model import Anthropic
from app.redaction import Redactor
from app.tools import Investigation
from tests.fakes import ALERT, AS_OF
from tests.test_agent import ALERT_TRIGGER, REPORT, Leaky


def answer(*content, stop="tool_use"):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": list(content),
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 120,
            "output_tokens": 300,
            "cache_read_input_tokens": 4000,
            "cache_creation_input_tokens": 50,
            "output_tokens_details": {"thinking_tokens": 180},
        },
    }


def fake_api(*answers):
    sent = []
    queue = list(answers)

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json=queue.pop(0), headers={"request-id": "req_1"})

    client = anthropic.Anthropic(
        api_key="test",
        http_client=anthropic.DefaultHttpxClient(
            transport=httpx2.MockTransport(handler)
        ),
        max_retries=0,
    )
    return Anthropic(client=client), sent


THINKING = {
    "type": "thinking",
    "thinking": "The bank call looks slow.",
    "signature": "sig",
}


def call(name, arguments, id="toolu_1"):
    return {"type": "tool_use", "id": id, "name": name, "input": arguments}


def run(model, source=None):
    return investigate(
        model,
        Investigation(source or Leaky(), ALERT, AS_OF),
        ALERT_TRIGGER,
        Redactor(b"k"),
    )


def test_the_request_caches_thinks_and_holds_the_report_strict():
    model, sent = fake_api(answer(THINKING, call("submit_report", REPORT)))
    run(model)
    request = sent[0]
    assert request["model"] == "claude-haiku-5-5"
    assert request["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert request["output_config"] == {"effort": "medium"}
    # A marker after the system prompt, and one for the growing conversation
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert request["cache_control"] == {"type": "ephemeral"}
    strict = {tool["name"] for tool in request["tools"] if tool.get("strict")}
    assert strict == {"submit_report"}


def test_an_answer_is_read_into_the_common_shape():
    model, _ = fake_api(
        answer(
            THINKING,
            {"type": "text", "text": "Checking logs."},
            call("list_changes", {}),
        )
    )
    turn = model.start("system", [], "first").reply()
    assert (
        turn.text == "Checking logs." and turn.thinking == "The bank call looks slow."
    )
    assert [(c.id, c.name) for c in turn.calls] == [("toolu_1", "list_changes")]
    assert turn.stop == "tool_use"
    usage = turn.usage
    assert (
        usage.input,
        usage.output,
        usage.cache_read,
        usage.cache_write,
        usage.thinking,
    ) == (120, 300, 4000, 50, 180)
    assert usage.prompt == 4170


def test_thinking_goes_back_unchanged_and_results_go_together():
    model, sent = fake_api(
        answer(
            THINKING,
            call("list_changes", {}, "toolu_1"),
            call("search_logs", {"service": "orders"}, "toolu_2"),
        ),
        answer(call("submit_report", REPORT, "toolu_3")),
    )
    run(model)
    assistant, results = sent[1]["messages"][1], sent[1]["messages"][2]
    assert assistant["content"][0] == THINKING
    assert [block["tool_use_id"] for block in results["content"]] == [
        "toolu_1",
        "toolu_2",
    ]


def test_no_sensitive_value_reaches_a_model_call():
    # The done-when of PROJECT.md Phase 4: seeded emails, card-like numbers
    # and merchant IDs never leave in a request body
    model, sent = fake_api(
        answer(call("search_logs", {"service": "gateway"})),
        answer(call("submit_report", REPORT, "toolu_2")),
    )
    run(model)
    bodies = json.dumps(sent)
    assert "[email:" in bodies  # the log line was sent, redacted
    for secret in ["user48213@example.com", "4111111111111111", "MRC000017"]:
        assert secret not in bodies
