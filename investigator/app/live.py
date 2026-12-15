"""The live source: asks the running system's backends (PROJECT.md 3.3)."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from app import config
from app.source import STEP, ChangeRecord, LogLine, Logs, Series, SourceError, Window

# The services whose logs the agent may read; the bank's are another
# company's (D78), and Postgres and Redis logs are not collected
LOG_SERVICES = ("gateway", "orders", "payments")

# What the agent may name in the change feed: the system's own components
CHANGE_SERVICES = ("gateway", "orders", "payments", "postgres", "redis")

# The lowest OpenTelemetry severity number of each level. Every logging
# library names levels its own way (Python WARNING, Java's SEVERE, Spring's
# ERROR), and Loki passes the names on as they came; the number means the
# same everywhere: 9-12 info, 13-16 warn, 17-20 error, 21-24 fatal
SEVERITY = {"debug": 5, "info": 9, "warn": 13, "error": 17, "fatal": 21}

# Logs are fetched in slices, each capped, so the lines spread over the whole
# window and no answer comes near Loki's 4 MB message limit, past which a
# query hangs instead of failing (D73). 200 lines with Java stack traces are
# about 0.5 MB
LOG_SLICE = timedelta(minutes=5)
LINES_PER_SLICE = 200
# Of a stack trace, the exception and the first frames: where it was thrown
STACK_FRAMES = 6


class LiveSource:
    def __init__(
        self,
        prometheus_url: str = config.PROMETHEUS_URL,
        loki_url: str = config.LOKI_URL,
        changes_file: Path = config.CHANGES_FILE,
        client: httpx.Client | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._prometheus = prometheus_url
        self._loki = loki_url
        self._changes_file = changes_file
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
            answer = self._get(
                "Loki",
                f"{self._loki}/loki/api/v1/query_range",
                {
                    "query": query,
                    "start": _nanoseconds(start),
                    "end": _nanoseconds(stop),
                    "limit": LINES_PER_SLICE,
                },
            )
            for stream in answer["data"]["result"]:
                lines += [
                    _log_line(stream["stream"], time, line)
                    for time, line in stream["values"]
                ]
            start = stop
        # A line exactly on the edge of two slices comes back from both
        lines = list(
            {(line.time, line.message, line.trace_id): line for line in lines}.values()
        )
        # The exact count, which a sample can't give: Loki counts without
        # sending the lines
        seconds = round((end - window.start).total_seconds())
        answer = self._get(
            "Loki",
            f"{self._loki}/loki/api/v1/query",
            {
                "query": f"sum(count_over_time({query} [{seconds}s]))",
                "time": _nanoseconds(end),
            },
        )
        counted = answer["data"]["result"]
        total = int(float(counted[0]["value"][1])) if counted else 0
        lines.sort(key=lambda line: (line.time, line.message))
        return Logs(lines, max(total, len(lines)))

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

    def _end(self, window: Window) -> datetime | None:
        """The window's end, but never past now: asked about the future,
        Prometheus repeats the last value for up to 5 minutes, which would look
        like data. None when the whole window is still to come."""
        end = min(window.end, self._now())
        return end if end > window.start else None

    def _get(self, backend: str, url: str, params: dict) -> dict:
        try:
            response = self._client.get(url, params=params)
        except httpx.HTTPError as error:
            raise SourceError(f"{backend} did not answer: {error!r}") from error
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
    if service not in LOG_SERVICES:
        raise ValueError(f"logs are kept for: {', '.join(LOG_SERVICES)}")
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


def _nanoseconds(time: datetime) -> int:
    return int(time.timestamp()) * 10**9 + time.microsecond * 1000
