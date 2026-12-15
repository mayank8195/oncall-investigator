"""The model interface: one shape for every provider (D70).

The agent loop sees only what is defined at the top of this file: a turn's
text, its tool calls, why it stopped and what it used. Everything about one
provider (its message format, its caching, its thinking blocks) stays inside
that provider's class. Only Anthropic is built (Gemini was dropped for
Phase 4, D84); another provider is another class with the same two methods.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

import anthropic

Stop = Literal["tool_use", "done", "max_tokens", "refused", "other"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    text: str
    error: bool = False


@dataclass(frozen=True)
class Usage:
    input: int = 0  # not from the cache
    output: int = 0  # thinking included
    cache_read: int = 0
    cache_write: int = 0
    thinking: int = 0  # the part of `output` spent reasoning

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input + other.input,
            self.output + other.output,
            self.cache_read + other.cache_read,
            self.cache_write + other.cache_write,
            self.thinking + other.thinking,
        )

    @property
    def prompt(self) -> int:
        """Every input token the request carried, cached or not."""
        return self.input + self.cache_read + self.cache_write


@dataclass(frozen=True)
class Turn:
    text: str  # what the model wrote for people to read
    thinking: str  # a summary of its reasoning; may be empty
    calls: list[ToolCall]
    stop: Stop
    usage: Usage
    seconds: float
    request_id: str = ""


class Conversation(Protocol):
    def reply(self) -> Turn: ...

    def add_results(self, results: list[ToolResult]) -> None: ...

    def add_text(self, text: str) -> None: ...


class Model(Protocol):
    provider: str
    name: str

    def start(self, system: str, tools: list[dict], first: str) -> Conversation: ...


@dataclass
class Anthropic:
    """Claude through the Messages API, with the hand-written loop's needs:
    adaptive thinking at a set effort (D68), prompt caching, strict tools."""

    name: str = "claude-haiku-5-5"
    effort: str = "medium"
    max_tokens: int = 16_000
    client: anthropic.Anthropic = field(
        default_factory=lambda: anthropic.Anthropic(max_retries=3)
    )
    provider: str = "anthropic"
    # When set, every raw response is also saved here as JSON: the recorded
    # answers that tests replay without calling the API (D74)
    record_to: Path | None = None

    def start(
        self, system: str, tools: list[dict], first: str
    ) -> "_AnthropicConversation":
        return _AnthropicConversation(self, system, tools, first)


class _AnthropicConversation:
    def __init__(self, model: Anthropic, system: str, tools: list[dict], first: str):
        self._model = model
        # A cache marker after the system prompt: tools and system prompt are
        # read from the cache on every call after the first. The growing
        # conversation is cached by the request's top-level marker
        self._system = [
            {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
        ]
        self._tools = [_tool(definition) for definition in tools]
        self._messages: list[dict] = [{"role": "user", "content": first}]

    def reply(self) -> Turn:
        started = time.monotonic()
        response = self._model.client.messages.create(
            model=self._model.name,
            max_tokens=self._model.max_tokens,
            system=self._system,
            tools=self._tools,
            messages=self._messages,
            # Thinking stays on (it is the default); "summarized" returns a
            # readable summary of it for the transcript, at no extra cost
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": self._model.effort},
            cache_control={"type": "ephemeral"},
        )
        seconds = time.monotonic() - started
        if self._model.record_to:
            self._model.record_to.mkdir(parents=True, exist_ok=True)
            (self._model.record_to / f"{response.id}.json").write_text(
                response.to_json()
            )
        # The whole content goes back next time, thinking blocks included and
        # unchanged: the API requires them as they came
        self._messages.append({"role": "assistant", "content": response.content})
        return _turn(response, seconds)

    def add_results(self, results: list[ToolResult]) -> None:
        # Every result of one turn in one message, in the order called
        self._messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": result.call_id,
                        "content": result.text,
                        "is_error": result.error,
                    }
                    for result in results
                ],
            }
        )

    def add_text(self, text: str) -> None:
        self._messages.append({"role": "user", "content": text})


def _tool(definition: dict) -> dict:
    tool = {key: definition[key] for key in ("name", "description", "input_schema")}
    if definition.get("strict"):
        tool["strict"] = True
    return tool


_STOPS: dict[str, Stop] = {
    "tool_use": "tool_use",
    "end_turn": "done",
    "max_tokens": "max_tokens",
    "refusal": "refused",
}


def _turn(response, seconds: float) -> Turn:
    usage = response.usage
    details = getattr(usage, "output_tokens_details", None)
    return Turn(
        text="\n".join(
            block.text for block in response.content if block.type == "text"
        ),
        thinking="\n".join(
            block.thinking for block in response.content if block.type == "thinking"
        ),
        calls=[
            ToolCall(block.id, block.name, block.input)
            for block in response.content
            if block.type == "tool_use"
        ],
        stop=_STOPS.get(response.stop_reason, "other"),
        usage=Usage(
            input=usage.input_tokens,
            output=usage.output_tokens,
            cache_read=usage.cache_read_input_tokens or 0,
            cache_write=usage.cache_creation_input_tokens or 0,
            thinking=details.thinking_tokens if details else 0,
        ),
        seconds=seconds,
        request_id=getattr(response, "_request_id", "") or "",
    )
