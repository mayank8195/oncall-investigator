"""What every telemetry source gives the tools, live or from a snapshot (PROJECT.md 3.3).

The live source asks Prometheus, Loki, Tempo and the change feed; the snapshot
source reads the same answers from a file. The tools only see this interface,
so the same investigation runs against either. What the two must do the same
way, choosing which lines and requests fit in an answer, is here too.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

# One point every 15 s: the rate at which services push metrics and Prometheus
# scrapes, so a finer step would only repeat values
STEP = timedelta(seconds=15)

# A trace search returns at most this many requests: the latest that match
TRACES_FOUND = 50

# Log levels, least severe first
LEVELS = ("debug", "info", "warn", "error", "fatal")

# Logs are fetched in slices, each capped, so the lines spread over the whole
# window and no answer comes near Loki's 4 MB message limit, past which a
# query hangs instead of failing (D73). 200 lines with Java stack traces are
# about 0.5 MB
LOG_SLICE = timedelta(minutes=5)
LINES_PER_SLICE = 200


class SourceError(Exception):
    """A source could not answer: unreachable, too slow, or an error from the backend."""


@dataclass(frozen=True)
class Window:
    """A stretch of time, fixed against the alert's start, never against the clock.

    "The 30 minutes before the alert" must mean the same points live and in a
    replay weeks later (D75), so every window is built from the alert's start.
    """

    start: datetime
    end: datetime

    @classmethod
    def around(cls, anchor: datetime, start_minutes: int, end_minutes: int) -> "Window":
        # A time without a zone is read as the Mac's local time by some code
        # and as UTC by other code: an off-by-hours window, silently
        if anchor.tzinfo is None:
            raise ValueError("the anchor needs a time zone")
        if start_minutes >= end_minutes:
            raise ValueError("a window must start before it ends")
        return cls(
            anchor + timedelta(minutes=start_minutes),
            anchor + timedelta(minutes=end_minutes),
        )


@dataclass(frozen=True)
class Series:
    """One line on a graph: its labels (empty when there is only one line) and its points."""

    labels: dict[str, str]
    points: list[tuple[datetime, float]]


@dataclass(frozen=True)
class LogLine:
    time: datetime
    level: str  # from the severity number: error, warn, info ...
    # The code that wrote it, e.g. com.kinnowpay.payments.charge.ChargeService
    logger: str
    message: str
    version: str  # the service's version when it wrote the line
    trace_id: str  # "" when the line was not written during a request
    exception_type: str  # "" when the line carries no exception
    exception_message: str
    stack: str  # the first frames only


@dataclass(frozen=True)
class Logs:
    # Oldest first; a sample when there are more than a call may fetch
    lines: list[LogLine]
    total: int  # every matching line in the window, sampled or not


@dataclass(frozen=True)
class ChangeRecord:
    """One entry of the change feed: a deploy, or a container starting, exiting or killed."""

    time: datetime
    service: str
    kind: str  # deploy, start, exit, oom
    details: dict


@dataclass(frozen=True)
class TraceMatch:
    """One request found by a trace search: the asked service's part of it."""

    trace_id: str
    start: datetime
    root: str  # where the request entered, e.g. "gateway: POST /orders/{order_id}/pay"
    span: str  # the asked service's span, e.g. "POST /charges"
    duration: float  # of that span, in seconds
    error: bool


@dataclass(frozen=True)
class Span:
    """One step of a request: a service handling it, or calling something."""

    span_id: str
    parent_id: str  # "" for the first step
    service: str
    name: str
    start: datetime
    duration: float  # seconds
    error: str  # "" when it went well; else the exception or status message
    attributes: dict[
        str, str
    ]  # the few that help: route, status code, called host, SQL


def latest_matches(matches: list[TraceMatch]) -> list[TraceMatch]:
    """The latest TRACES_FOUND requests, slowest first."""
    latest = sorted(
        matches, key=lambda match: (match.start, match.trace_id), reverse=True
    )[:TRACES_FOUND]
    return sorted(latest, key=lambda match: (-match.duration, match.trace_id))


def sample(lines: list[LogLine], window: Window) -> list[LogLine]:
    """The lines the live source would fetch of all that match: the latest
    LINES_PER_SLICE of each slice, slices counted from the window's start."""
    slices: dict[int, list[LogLine]] = defaultdict(list)
    for line in sorted(lines, key=lambda line: (line.time, line.message)):
        slices[(line.time - window.start) // LOG_SLICE].append(line)
    return [
        line for number in sorted(slices) for line in slices[number][-LINES_PER_SLICE:]
    ]


class Source(Protocol):
    def metric(self, query: str, window: Window) -> list[Series]:
        """The query's series over the window, one point per STEP. Only queries
        from the curated catalog (app/metrics.py) are ever asked (D66), so a
        snapshot can hold the answer to each of them."""
        ...

    def logs(self, service: str, window: Window, level: str, contains: str) -> Logs:
        """A service's lines at `level` or more severe, holding `contains` (any
        case; "" for all). The lines are capped per call (D73); the total is
        exact."""
        ...

    def changes(self, window: Window) -> list[ChangeRecord]:
        """Deploys and container events of the system's own components, oldest first."""
        ...

    def find_traces(
        self, service: str, window: Window, min_seconds: float, errors_only: bool
    ) -> list[TraceMatch]:
        """Requests the service handled in the window that took at least
        `min_seconds` (and failed, if `errors_only`): the latest TRACES_FOUND,
        slowest first."""
        ...

    def trace(self, trace_id: str) -> list[Span]:
        """Every step of one request, as the order they started in; [] when unknown."""
        ...
