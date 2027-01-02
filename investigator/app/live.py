"""The live source: asks the running system's backends (PROJECT.md 3.3)."""

import base64
import json
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from app import config
from app.source import (
    LINES_PER_SLICE,
    LOG_SLICE,
    STEP,
    TRACES_FOUND,
    ChangeRecord,
    LogLine,
    Logs,
    Series,
    SourceError,
    Span,
    TraceMatch,
    Window,
    latest_matches,
)

# The services whose logs and traces the agent may read; the bank's are
# another company's (D78), and Postgres and Redis send neither
SERVICES = ("gateway", "orders", "payments")

# What the agent may name in the change feed: the system's own components
CHANGE_SERVICES = ("gateway", "orders", "payments", "postgres", "redis")

# The lowest OpenTelemetry severity number of each level. Every logging
# library names levels its own way (Python WARNING, Java's SEVERE, Spring's
# ERROR), and Loki passes the names on as they came; the number means the
# same everywhere: 9-12 info, 13-16 warn, 17-20 error, 21-24 fatal
SEVERITY = {"debug": 5, "info": 9, "warn": 13, "error": 17, "fatal": 21}

# When every line is wanted (a snapshot), how many one request may return. An
# answer over 4 MB gets lost inside Loki and the request times out; a line with
# a Java stack trace is about 9 KB, so 500 of them are already too many
LINES_PER_REQUEST = 100
# Of a stack trace, the exception and the first frames: where it was thrown
STACK_FRAMES = 6

# Traces are searched a minute at a time, with a limit no minute reaches.
# At its limit, Tempo returns whichever matches it met first: a few seconds
# of the window, others each time it is asked. Its most_recent option often
# missed the latest ones on windows of 15 minutes (measured 1 Jan 2027)
TRACE_SLICE = timedelta(minutes=1)
TRACES_PER_SLICE = 5000

# The attributes of a step worth reading; the rest (client ports, thread
# names, user agents) are the same on every request
SPAN_ATTRIBUTES = (
    "http.route",
    "http.response.status_code",
    "server.address",
    "db.system",
    "db.name",
    "db.operation",
    "db.statement",
    "error.type",
)
STATEMENT_CHARS = 300
# Spans of services the agent may not see: the bank is another company's (D78)
HIDDEN_SERVICES = {"mock-bank"}


class LiveSource:
    def __init__(
        self,
        prometheus_url: str = config.PROMETHEUS_URL,
        loki_url: str = config.LOKI_URL,
        changes_file: Path = config.CHANGES_FILE,
        tempo_url: str = config.TEMPO_URL,
        client: httpx.Client | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._prometheus = prometheus_url
        self._loki = loki_url
        self._changes_file = changes_file
        self._tempo = tempo_url
        self._client = client or httpx.Client(timeout=config.QUERY_TIMEOUT_SECONDS + 2)
        self._now = now

    def metric(self, query: str, window: Window) -> list[Series]:
        end = self._end(window)
        if end is None:
            return []
        answer = self._get(
            "Prometheus",
            f"{self._prometheus}/api/v1/query_range",
            {
                "query": query,
                "start": window.start.timestamp(),
                "end": end.timestamp(),
                "step": STEP.total_seconds(),
                # Prometheus stops the query itself, so it doesn't keep working
                # after we have given up. Plain seconds: it can't read "10.0s"
                "timeout": config.QUERY_TIMEOUT_SECONDS,
            },
        )
        series = [
            Series(
                labels=result["metric"],
                points=[
                    (datetime.fromtimestamp(time, UTC), float(value))
                    for time, value in result["values"]
                ],
            )
            for result in answer["data"]["result"]
        ]
        # Always in the same order, so the same data gives the same text
        return sorted(series, key=lambda one: sorted(one.labels.items()))

    def logs(self, service: str, window: Window, level: str, contains: str) -> Logs:
        query = _log_query(service, level, contains)
        end = self._end(window)
        if end is None:
            return Logs([], 0)
        lines = []
        start = window.start
        while start < end:
            stop = min(start + LOG_SLICE, end)
            lines += self._lines(query, start, stop, LINES_PER_SLICE)
            start = stop
        # A line exactly on the edge of two slices comes back from both
        lines = _without_repeats(lines)
        # The exact count, which a sample can't give: Loki counts without
        # sending the lines
        milliseconds = round((end - window.start).total_seconds() * 1000)
        answer = self._get(
            "Loki",
            f"{self._loki}/loki/api/v1/query",
            {
                "query": f"sum(count_over_time({query} [{milliseconds}ms]))",
                "time": _nanoseconds(end),
            },
        )
        counted = answer["data"]["result"]
        total = int(float(counted[0]["value"][1])) if counted else 0
        lines.sort(key=lambda line: (line.time, line.message))
        return Logs(lines, max(total, len(lines)))

    def every_line(self, service: str, window: Window) -> list[LogLine]:
        """All of a service's lines at info or more severe, for a snapshot."""
        query = _log_query(service, "info", "")

        def read(start: datetime, stop: datetime) -> list[LogLine]:
            lines = self._lines(query, start, stop, LINES_PER_REQUEST)
            if len(lines) < LINES_PER_REQUEST:
                return lines
            # Cut off at the limit: read each half by itself
            middle = start + (stop - start) / 2
            return read(start, middle) + read(middle, stop)

        lines, start = [], window.start
        while start < window.end:
            stop = min(start + LOG_SLICE, window.end)
            lines += read(start, stop)
            start = stop
        return sorted(
            _without_repeats(lines), key=lambda line: (line.time, line.message)
        )

    def _lines(
        self, query: str, start: datetime, stop: datetime, limit: int
    ) -> list[LogLine]:
        """The latest `limit` lines of a stretch."""
        answer = self._get(
            "Loki",
            f"{self._loki}/loki/api/v1/query_range",
            {
                "query": query,
                "start": _nanoseconds(start),
                "end": _nanoseconds(stop),
                "limit": limit,
            },
        )
        return [
            _log_line(stream["stream"], time, line)
            for stream in answer["data"]["result"]
            for time, line in stream["values"]
        ]

    def changes(self, window: Window) -> list[ChangeRecord]:
        try:
            text = self._changes_file.read_text()
        except FileNotFoundError:
            return []
        records = []
        for raw in text.splitlines():
            entry = json.loads(raw)
            time = datetime.fromisoformat(entry["time"])
            if (
                entry["service"] in CHANGE_SERVICES
                and window.start <= time <= window.end
            ):
                records.append(_change_record(entry, time))
        return sorted(records, key=lambda record: record.time)

    def find_traces(
        self, service: str, window: Window, min_seconds: float, errors_only: bool
    ) -> list[TraceMatch]:
        # Built from checked values only, never from the model's text
        if service not in SERVICES:
            raise ValueError(f"traces are searched for: {', '.join(SERVICES)}")
        if not 0 <= min_seconds <= 60:
            raise ValueError("the minimum duration is between 0 and 60 seconds")
        end = self._end(window)
        if end is None:
            return []
        # Back from the end, a minute at a time, until there are enough
        matches: list[TraceMatch] = []
        stop = end
        while stop > window.start and len(matches) < TRACES_FOUND:
            start = max(window.start, stop - TRACE_SLICE)
            matches += self._requests(service, start, stop, min_seconds, errors_only)
            stop = start
        return latest_matches(matches)

    def every_request(self, service: str, window: Window) -> list[TraceMatch]:
        """All the requests a service handled, for a snapshot."""
        matches, start = [], window.start
        while start < window.end:
            stop = min(start + TRACE_SLICE, window.end)
            matches += self._requests(service, start, stop, 0, False)
            start = stop
        return matches

    def _requests(
        self,
        service: str,
        start: datetime,
        stop: datetime,
        min_seconds: float,
        errors_only: bool,
    ) -> list[TraceMatch]:
        """Every matching request that started in this short stretch."""
        # kind=server: the requests the service handled, not its own calls out
        conditions = [f'resource.service.name="{service}"', "kind=server"]
        if min_seconds:
            conditions.append(f"duration >= {round(min_seconds * 1000)}ms")
        if errors_only:
            conditions.append("status=error")
        answer = self._get(
            "Tempo",
            f"{self._tempo}/api/search",
            {
                "q": "{" + " && ".join(conditions) + "} | select(name, status)",
                # Whole seconds only, so a little more is asked for and the
                # rest left out below
                "start": math.floor(start.timestamp()),
                "end": math.ceil(stop.timestamp()),
                "limit": TRACES_PER_SLICE,
                "spss": 10,
            },
        )
        traces = answer.get("traces", [])
        if len(traces) >= TRACES_PER_SLICE:
            raise SourceError("Tempo holds too many requests to search this minute")
        matches = [
            _trace_match(found, span)
            for found in traces
            for span in found["spanSets"][0]["spans"]
        ]
        return [match for match in matches if start <= match.start < stop]

    def trace(self, trace_id: str) -> list[Span]:
        # The ID comes from the model and goes into a URL: hex only
        if not re.fullmatch(r"[0-9a-f]{16,32}", trace_id):
            raise ValueError("a trace ID is 32 hexadecimal characters")
        trace_id = trace_id.zfill(32)
        answer = self._get(
            "Tempo", f"{self._tempo}/api/v2/traces/{trace_id}", {}, missing=True
        )
        if answer is None:
            return []
        spans = []
        for resource in answer.get("trace", {}).get("resourceSpans", []):
            fields = {
                item["key"]: _value(item["value"])
                for item in resource["resource"]["attributes"]
            }
            service = fields.get("service.name", "")
            if service in HIDDEN_SERVICES:
                continue
            for scope in resource.get("scopeSpans", []):
                spans += [_span(service, raw) for raw in scope.get("spans", [])]
        return sorted(spans, key=lambda span: (span.start, span.span_id))

    def _end(self, window: Window) -> datetime | None:
        """The window's end, but never past now: asked about the future,
        Prometheus repeats the last value for up to 5 minutes, which would look
        like data. None when the whole window is still to come."""
        end = min(window.end, self._now())
        return end if end > window.start else None

    def _get(
        self, backend: str, url: str, params: dict, missing: bool = False
    ) -> dict | None:
        """The answer as JSON. With `missing`, None for a 404 (a trace ID Tempo doesn't know)."""
        try:
            response = self._client.get(url, params=params)
        except httpx.HTTPError as error:
            raise SourceError(f"{backend} did not answer: {error!r}") from error
        if missing and response.status_code == 404:
            return None
        if response.status_code != 200:
            try:
                reason = response.json()["error"]
            except (ValueError, KeyError):
                reason = response.text[:200]
            raise SourceError(f"{backend} answered {response.status_code}: {reason}")
        return response.json()


def _log_query(service: str, level: str, contains: str) -> str:
    # The service, level and text come from the model: each is checked or
    # escaped before it becomes part of LogQL
    if service not in SERVICES:
        raise ValueError(f"logs are kept for: {', '.join(SERVICES)}")
    if level not in SEVERITY:
        raise ValueError(f"level is one of: {', '.join(SEVERITY)}")
    if len(contains) > 200 or "`" in contains:
        raise ValueError(
            "the text to look for must be under 200 characters, without backticks"
        )
    query = f'{{service_name="{service}"}} | severity_number >= {SEVERITY[level]}'
    if contains:
        # Any case, and every character taken literally. Python's re.escape
        # would also escape spaces, which RE2, Loki's regex engine, may refuse
        literal = re.sub(r"([\\.+*?()|\[\]{}^$])", r"\\\1", contains)
        query += f" |~ `(?i){literal}`"
    return query


def _log_line(fields: dict, time: str, message: str) -> LogLine:
    stack = fields.get("exception_stacktrace", "")
    return LogLine(
        time=datetime.fromtimestamp(int(time) / 1e9, UTC),
        level=_level(fields),
        logger=fields.get("scope_name", ""),
        message=message,
        version=fields.get("service_version", ""),
        trace_id=fields.get("trace_id", ""),
        exception_type=fields.get("exception_type", ""),
        exception_message=fields.get("exception_message", ""),
        stack="\n".join(stack.splitlines()[: STACK_FRAMES + 1]),
    )


def _level(fields: dict) -> str:
    try:
        number = int(fields["severity_number"])
    except (KeyError, ValueError):
        return fields.get("detected_level", "unknown").lower()
    return max(
        (name for name, lowest in SEVERITY.items() if number >= lowest),
        key=SEVERITY.get,
        default="trace",
    )


def _without_repeats(lines: list[LogLine]) -> list[LogLine]:
    return list(
        {(line.time, line.message, line.trace_id): line for line in lines}.values()
    )


def _trace_match(found: dict, span: dict) -> TraceMatch:
    attributes = {item["key"]: _value(item["value"]) for item in span["attributes"]}
    return TraceMatch(
        # Tempo's search drops leading zeros; logs and the trace API use all
        # 32 characters, so the same ID looks the same
        trace_id=found["traceID"].zfill(32),
        start=_from_nanoseconds(span["startTimeUnixNano"]),
        root=f"{found.get('rootServiceName', '?')}: {found.get('rootTraceName', '?')}",
        span=span.get("name", ""),
        duration=int(span["durationNanos"]) / 1e9,
        error=attributes.get("status") == "error",
    )


def _change_record(entry: dict, time: datetime) -> ChangeRecord:
    if entry["kind"] == "deploy":
        keep = ["version", "previous_version", "changes", "message", "author", "result"]
        keep += ["rolled_back", "problems"]
        return ChangeRecord(time, entry["service"], "deploy", _only(entry, keep))
    kind = {"start": "start", "die": "exit", "oom": "oom"}[entry["action"]]
    return ChangeRecord(
        time, entry["service"], kind, _only(entry, ["exit_code", "restart_count"])
    )


def _only(entry: dict, keys: list[str]) -> dict:
    return {key: entry[key] for key in keys if key in entry}


def _span(service: str, raw: dict) -> Span:
    attributes = {
        item["key"]: _value(item["value"]) for item in raw.get("attributes", [])
    }
    kept = {key: str(attributes[key]) for key in SPAN_ATTRIBUTES if key in attributes}
    if "db.statement" in kept:
        kept["db.statement"] = kept["db.statement"][:STATEMENT_CHARS]
    start = _from_nanoseconds(raw["startTimeUnixNano"])
    return Span(
        span_id=_hex(raw["spanId"]),
        parent_id=_hex(raw.get("parentSpanId", "")),
        service=service,
        name=raw["name"],
        start=start,
        duration=(int(raw["endTimeUnixNano"]) - int(raw["startTimeUnixNano"])) / 1e9,
        error=_error(raw),
        attributes=kept,
    )


def _error(raw: dict) -> str:
    """What went wrong, from the exception the step recorded or its status; "" if nothing."""
    if raw.get("status", {}).get("code") != "STATUS_CODE_ERROR":
        return ""
    for event in raw.get("events", []):
        if event.get("name") == "exception":
            fields = {
                item["key"]: _value(item["value"])
                for item in event.get("attributes", [])
            }
            return f"{fields.get('exception.type', '')}: {fields.get('exception.message', '')}".strip(
                ": "
            )
    return raw["status"].get("message") or "error"


def _value(value: dict):
    # OTLP JSON wraps every value in its type: {"stringValue": "x"}, {"intValue": "3"}
    return next(iter(value.values()), "")


def _hex(span_id: str) -> str:
    # Tempo's trace API sends span IDs in base64; hex is how every other tool shows them
    return base64.b64decode(span_id).hex() if span_id else ""


def _from_nanoseconds(value: str) -> datetime:
    return datetime.fromtimestamp(int(value) / 1e9, UTC)


def _nanoseconds(time: datetime) -> int:
    return int(time.timestamp()) * 10**9 + time.microsecond * 1000
