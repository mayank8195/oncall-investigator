"""Snapshots: an incident's telemetry saved to a file, so an investigation can
be run again later without the live system (PROJECT.md 7.1).

`capture()` saves everything the tools can ask for, not only what one
investigation asked: another prompt or model asks other questions. `Snapshot`
then answers from the file exactly as the live source would have:

- metrics and changes: as far back as a tool can look (3 hours), every
  metric of the catalog;
- logs: every line of the last hour. The live source's cap per slice is
  applied when answering, so a replay sees the same sample;
- traces: the last 40 minutes. A search returns the latest 50 matches, so
  only requests that can be among them are kept, each with all its steps,
  and the requests named by log lines.

Logs and traces reach less far back than the tools allow: in Phase 4's 57
investigations no log search started more than 40 minutes before the alert
and no trace search more than 35. A question past that is refused, saying how
far back it can go.

The answers are stored as the source gave them, before they are summarized
and written out as text, so a change to the summaries or the text can be
measured on old snapshots.
"""

import gzip
import json
from bisect import bisect_left, insort
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

from app.logs import group
from app.metrics import CATALOG
from app.source import (
    LEVELS,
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
    sample,
)

FORMAT = 2
# How far back each kind reaches, in minutes before the alert. Metrics and
# changes: as far as a tool may ask (app/tools.py)
REACH = {"metrics": 180, "changes": 180, "logs": 60, "traces": 40}
SERVICES = ("gateway", "orders", "payments")
# Questions asked of a backend at once while capturing
PARALLEL = 8


def capture(source, trigger: dict, anchor: datetime, as_of: datetime) -> dict:
    """Everything the tools could be told about this incident at `as_of`.

    Any failure stops it: a snapshot with a hole would look like a system
    with no data."""

    def window(kind: str) -> Window:
        return Window(anchor - timedelta(minutes=REACH[kind]), as_of)

    queries = sorted(
        {
            metric.query(target)
            for metric in CATALOG.values()
            for target in metric.targets
        }
    )
    with ThreadPoolExecutor(PARALLEL) as pool:
        series = pool.map(
            lambda query: source.metric(query, window("metrics")), queries
        )
        metrics = {
            query: [_series_to_json(one) for one in found]
            for query, found in zip(queries, series, strict=True)
        }
        lines = {
            service: source.every_line(service, window("logs")) for service in SERVICES
        }
        requests = {
            service: [
                match
                for bucket in _minutes(
                    source.every_request(service, window("traces")), anchor
                )
                for match in reachable(bucket)
            ]
            for service in SERVICES
        }
        wanted = {
            match.trace_id for matches in requests.values() for match in matches
        } | {trace_id for found in lines.values() for trace_id in _named(found, anchor)}
        trace_ids = sorted(wanted)
        traces = dict(zip(trace_ids, pool.map(source.trace, trace_ids), strict=True))
    return {
        "format": FORMAT,
        "anchor": anchor.isoformat(),
        "as_of": as_of.isoformat(),
        "trigger": trigger,
        "reach": REACH,
        "metrics": metrics,
        "changes": [_timed(one, "time") for one in source.changes(window("changes"))],
        "logs": {
            service: [_timed(line, "time") for line in found]
            for service, found in lines.items()
        },
        "requests": {
            service: [_timed(match, "start") for match in matches]
            for service, matches in requests.items()
        },
        "traces": {
            trace_id: [_timed(span, "start") for span in spans]
            for trace_id, spans in traces.items()
        },
    }


def save(snapshot: dict, path: Path) -> None:
    """Written under another name first: a crash must not leave half a file
    that looks like a snapshot."""
    path.parent.mkdir(parents=True, exist_ok=True)
    unfinished = path.with_name(path.name + ".part")
    with gzip.open(unfinished, "wt", encoding="utf-8") as file:
        json.dump(snapshot, file, separators=(",", ":"))
    unfinished.rename(path)


class Snapshot:
    def __init__(self, path: Path):
        with gzip.open(path, "rt", encoding="utf-8") as file:
            data = json.load(file)
        if data.get("format") != FORMAT:
            raise ValueError(
                f"{path} is snapshot format {data.get('format')}, not {FORMAT}"
            )
        self.anchor = datetime.fromisoformat(data["anchor"])
        self.as_of = datetime.fromisoformat(data["as_of"])
        self.trigger = data["trigger"]
        self._reach = data["reach"]
        self._metrics = data["metrics"]
        self._changes = [_untimed(ChangeRecord, one, "time") for one in data["changes"]]
        self._logs = {
            service: [_untimed(LogLine, line, "time") for line in lines]
            for service, lines in data["logs"].items()
        }
        self._requests = {
            service: [_untimed(TraceMatch, match, "start") for match in matches]
            for service, matches in data["requests"].items()
        }
        self._traces = data["traces"]

    def metric(self, query: str, window: Window) -> list[Series]:
        self._check("metrics", window)
        if query not in self._metrics:
            # The catalog gained or changed a metric after the capture
            raise SourceError("this metric was not kept for this time")
        start, end = _ms(window.start), _ms(window.end)
        found = []
        for one in self._metrics[query]:
            points = [
                (_from_ms(time, window.start), value)
                for time, value in one["points"]
                if start <= time <= end
            ]
            # Prometheus leaves out a series with no points in the window
            if points:
                found.append(Series(one["labels"], points))
        return found

    def logs(self, service: str, window: Window, level: str, contains: str) -> Logs:
        self._check("logs", window)
        severe = LEVELS[LEVELS.index(level) :]
        lines = [
            line
            for line in self._logs[service]
            if window.start <= line.time < window.end
            and line.level in severe
            and contains.lower() in line.message.lower()
        ]
        return Logs(sample(lines, window), len(lines))

    def changes(self, window: Window) -> list[ChangeRecord]:
        self._check("changes", window)
        return [one for one in self._changes if window.start <= one.time <= window.end]

    def find_traces(
        self, service: str, window: Window, min_seconds: float, errors_only: bool
    ) -> list[TraceMatch]:
        self._check("traces", window)
        shortest = round(min_seconds * 1000) / 1000
        return latest_matches(
            [
                match
                for match in self._requests[service]
                if window.start <= match.start < window.end
                and match.duration >= shortest
                and (match.error or not errors_only)
            ]
        )

    def trace(self, trace_id: str) -> list[Span]:
        spans = self._traces.get(trace_id.zfill(32))
        if spans is None:
            raise SourceError("this request's trace was not kept")
        return [_untimed(Span, span, "start") for span in spans]

    def _check(self, kind: str, window: Window) -> None:
        minutes = self._reach[kind]
        if window.start < self.anchor - timedelta(minutes=minutes):
            raise SourceError(
                f"{kind} are kept only from {minutes} minutes before the alert; "
                "ask for a later window"
            )


def longest_gap(snapshot: dict, minutes: int = 30) -> float:
    """The longest stretch without measurements in the last minutes before
    `as_of`, in seconds: a hole means the machine stood still. Read from the
    database server's CPU, which no fault restarts."""
    end = _ms(datetime.fromisoformat(snapshot["as_of"]))
    start = end - minutes * 60_000
    series = snapshot["metrics"][CATALOG["cpu_cores"].query("postgres")]
    times = [time for one in series for time, _ in one["points"] if time >= start]
    edges = [start, *times, end]
    return max(b - a for a, b in pairwise(edges)) / 1000


def reachable(matches: list[TraceMatch]) -> list[TraceMatch]:
    """Of one minute's requests, those a search could return.

    A search returns the latest TRACES_FOUND requests at least as slow as
    asked (and failed, if asked), and its window ends on a whole minute or at
    `as_of`. So a request can be returned only if fewer than that many later
    ones in its minute are at least as slow: any lower limit lets in more."""
    later: list[float] = []  # durations, sorted
    later_failed: list[float] = []
    kept = []
    for match in sorted(
        matches, key=lambda one: (one.start, one.trace_id), reverse=True
    ):
        slower = len(later) - bisect_left(later, match.duration)
        slower_failed = len(later_failed) - bisect_left(later_failed, match.duration)
        if slower < TRACES_FOUND or (match.error and slower_failed < TRACES_FOUND):
            kept.append(match)
        insort(later, match.duration)
        if match.error:
            insort(later_failed, match.duration)
    return kept


def _named(lines: list[LogLine], anchor: datetime) -> set[str]:
    """The traces a log search can point to: it shows each pattern's latest
    line, and its window ends on a whole minute or at `as_of`."""
    return {
        pattern.example.trace_id
        for bucket in _minutes(lines, anchor)
        for pattern in group(bucket)
        if pattern.example.trace_id
    }


def _minutes(items: list, anchor: datetime) -> list[list]:
    """The items by whole minutes before and after the alert."""
    buckets = defaultdict(list)
    for item in items:
        time = item.time if isinstance(item, LogLine) else item.start
        buckets[(time - anchor) // timedelta(minutes=1)].append(item)
    return [buckets[minute] for minute in sorted(buckets)]


def _ms(time: datetime) -> int:
    # Prometheus rounds times to the millisecond
    return round(time.timestamp() * 1000)


def _from_ms(time: int, like: datetime) -> datetime:
    return datetime.fromtimestamp(time / 1000, like.tzinfo)


def _series_to_json(series: Series) -> dict:
    return {
        "labels": series.labels,
        "points": [[_ms(time), value] for time, value in series.points],
    }


def _timed(record, field: str) -> dict:
    return {**record.__dict__, field: getattr(record, field).isoformat()}


def _untimed(kind: type, saved: dict, field: str):
    return kind(**{**saved, field: datetime.fromisoformat(saved[field])})
