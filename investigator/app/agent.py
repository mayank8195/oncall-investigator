"""The agent loop, written by hand with no framework (PROJECT.md 3.3, 4C).

One step is one model call: the model reads everything so far and answers
with text, tool calls, or its report. The loop runs every tool call of the
step, sends all their results back together, and goes again, until the
model submits a report that passes the report's checks, or a limit is
reached.

Every run ends with a valid report. When a limit is reached, the model gets
one more turn to report what it has; if it still doesn't, the loop writes
an "inconclusive" report itself, saying why (PROJECT.md 4C).

Two things happen to every text before the model sees it: redaction (D77),
and, for tool output, a <data> wrapper, so the model can tell data from
instructions (D68).
"""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from app import prompts, tools
from app.model import Model, ToolResult, Turn, Usage
from app.redaction import Redactor
from app.report import Report, RootCause
from app.tools import TOOLS, Investigation, Tool

# An event: its type and its payload (PROJECT.md Appendix D)
Emit = Callable[[str, dict], None]


@dataclass(frozen=True)
class Limits:
    steps: int = 15  # model calls
    tokens: int = 600_000  # every token sent and received, summed over the calls
    seconds: float = 300
    # One request's prompt. Past 100K, Haiku 5.5 costs five times as much (D69)
    prompt_tokens: int = 100_000


DEFAULT_LIMITS = Limits()


@dataclass(frozen=True)
class Setup:
    """What one version of the agent is told and may use. The benchmark
    compares versions by changing one of these at a time (evals/agents.py)."""

    system: str = prompts.SYSTEM
    tools: tuple[Tool, ...] = tuple(TOOLS)


DEFAULT_SETUP = Setup()


@dataclass(frozen=True)
class Outcome:
    report: Report
    # How it ended: "report" (the model's own), or why the loop wrote one:
    # "steps", "tokens", "seconds", "prompt_tokens", "no_report", "refused", "error"
    ended: str
    steps: int
    usage: Usage
    seconds: float


WRAP_UP = (
    "You have reached the investigation's {limit} limit. Call submit_report now with "
    "what you have found; use status 'inconclusive' if it isn't settled."
)
NUDGE = (
    "Continue with the tools, or call submit_report if you have reached a conclusion."
)
# How often the model may answer with text alone before the loop stops it
NUDGES = 2


def investigate(
    model: Model,
    investigation: Investigation,
    trigger: dict,
    redactor: Redactor,
    emit: Emit = lambda kind, data: None,
    limits: Limits = DEFAULT_LIMITS,
    setup: Setup = DEFAULT_SETUP,
) -> Outcome:
    started = time.monotonic()
    first = redactor.redact(
        prompts.first_message(trigger, investigation.anchor, investigation.as_of)
    )
    emit(
        "investigation.started",
        {
            "provider": model.provider,
            "model": model.name,
            "trigger": first,
            "anchor": investigation.anchor.isoformat(),
            "as_of": investigation.as_of.isoformat(),
        },
    )
    usage, steps, nudges, wrapping_up = Usage(), 0, 0, ""

    def end(why: str, detail: str) -> Outcome:
        report = _unfinished(detail)
        emit(
            "report.ready", {"report": report.model_dump(), "by": "loop", "ended": why}
        )
        return Outcome(report, why, steps, usage, time.monotonic() - started)

    try:
        conversation = model.start(
            setup.system, [tool.definition() for tool in setup.tools], first
        )
        while True:
            turn = conversation.reply()
            steps += 1
            usage += turn.usage
            _tell(emit, turn, usage)
            if turn.stop == "refused":
                return end("refused", "the model declined to continue")

            report, results = None, []
            for call in turn.calls:
                emit(
                    "tool.called",
                    {"id": call.id, "name": call.name, "arguments": call.arguments},
                )
                if call.name == "submit_report":
                    report, result = _check(call.arguments, call.id)
                    if result:
                        results.append(result)
                        emit(
                            "tool.result",
                            {
                                "id": call.id,
                                "name": call.name,
                                "error": True,
                                "text": result.text,
                            },
                        )
                    continue
                ran = time.monotonic()
                outcome = tools.run(
                    investigation, call.name, call.arguments, setup.tools
                )
                text = _data(redactor.redact(outcome.text))
                results.append(ToolResult(call.id, text, outcome.error))
                emit(
                    "tool.result",
                    {
                        "id": call.id,
                        "name": call.name,
                        "error": outcome.error,
                        "summary": outcome.text.splitlines()[0][:200]
                        if outcome.text
                        else "",
                        "chars": len(text),
                        "seconds": round(time.monotonic() - ran, 3),
                        "text": text,
                    },
                )
            if report:
                emit(
                    "report.ready",
                    {"report": report.model_dump(), "by": "model", "ended": "report"},
                )
                return Outcome(
                    report, "report", steps, usage, time.monotonic() - started
                )

            if wrapping_up:
                return end(
                    wrapping_up, f"it reached its {wrapping_up} limit before reporting"
                )
            if results:
                conversation.add_results(results)
            limit = _limit(limits, steps, usage, turn, time.monotonic() - started)
            if limit:
                wrapping_up = limit
                conversation.add_text(WRAP_UP.format(limit=limit.replace("_", " ")))
            elif not turn.calls:
                if nudges == NUDGES:
                    return end(
                        "no_report",
                        "the model stopped using the tools without reporting",
                    )
                nudges += 1
                conversation.add_text(NUDGE)
    # Any failure, of the API or of our own code, still ends in a report
    except Exception as error:  # noqa: BLE001
        emit("investigation.failed", {"reason": f"{type(error).__name__}: {error}"})
        return end("error", f"{type(error).__name__}: {error}")


def _tell(emit: Emit, turn: Turn, usage: Usage) -> None:
    if turn.thinking:
        emit("agent.thinking", {"text": turn.thinking})
    if turn.text:
        emit("agent.message", {"text": turn.text})
    emit(
        "usage",
        {
            "step": turn.usage.__dict__,
            "total": usage.__dict__,
            "seconds": round(turn.seconds, 2),
            "stop": turn.stop,
            "request_id": turn.request_id,
        },
    )


def _check(arguments: dict, call_id: str) -> tuple[Report | None, ToolResult | None]:
    """The model's report if it passes the report's checks; else an error for the model."""
    try:
        return Report.model_validate(arguments), None
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in problem['loc']) or 'report'}: {problem['msg']}"
            for problem in error.errors()
        )
        return None, ToolResult(
            call_id,
            f"The report was not accepted: {problems}. Fix it and call submit_report again.",
            True,
        )


def _limit(limits: Limits, steps: int, usage: Usage, turn: Turn, seconds: float) -> str:
    if steps >= limits.steps:
        return "steps"
    if usage.prompt + usage.output >= limits.tokens:
        return "tokens"
    if seconds >= limits.seconds:
        return "seconds"
    if turn.usage.prompt >= limits.prompt_tokens:
        return "prompt_tokens"
    return ""


_CLOSING = re.compile(r"</\s*data\s*>", re.IGNORECASE)


def _data(text: str) -> str:
    # Text that closes the wrapper early (a log line can hold "</data>") is
    # disarmed, so nothing in tool output can pose as being outside it
    return f"<data>\n{_CLOSING.sub('[/data]', text)}\n</data>"


def _unfinished(why: str) -> Report:
    return Report(
        status="inconclusive",
        root_cause=RootCause(
            owner="unknown",
            failure_mode="other",
            description=f"The investigation ended without a report: {why}.",
        ),
        confidence="low",
        evidence=[],
        ruled_out=[],
        timeline=[],
        recommended_actions=[
            "Investigate by hand; the transcript holds what was found so far."
        ],
        stakeholder_summary="The automatic investigation could not reach a conclusion; an engineer needs to look.",
    )
