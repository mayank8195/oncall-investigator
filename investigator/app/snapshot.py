"""Snapshots: an incident's telemetry saved to a file, so an investigation can
be run again later without the live system (PROJECT.md 7.1).

This is the first version (Phase 4): `Recorder` wraps any source and writes
down every question asked of it with its answer; `Snapshot` answers the same
questions from the file, and refuses any other. Phase 5 widens what is
captured, so a replay can answer questions the live run didn't ask.

The answers are stored as the source gave them, before they are summarized
and written out as text. A change to the summaries or the text can then be
measured on old snapshots, which is what experiment E1 does.
"""

import json
from datetime import datetime
from pathlib import Path

from app.source import (
    ChangeRecord,
    LogLine,
    Logs,
    Series,
    SourceError,
    Span,
    TraceMatch,
    Window,
)

FORMAT = 1


class Recorder:
    def __init__(self, source):
        self._source = source
        self.calls: list[dict] = []

    def metric(self, query: str, window: Window) -> list[Series]:
        return self._ask(
            "metric",
            {"query": query, **_window(window)},
            lambda: self._source.metric(query, window),
            _series,
        )

    def logs(self, service: str, window: Window, level: str, contains: str) -> Logs:
        arguments = {
            "service": service,
            "level": level,
            "contains": contains,
            **_window(window),
        }
        return self._ask(
            "logs",
            arguments,
            lambda: self._source.logs(service, window, level, contains),
            _logs,
        )

    def changes(self, window: Window) -> list[ChangeRecord]:
        return self._ask(
            "changes", _window(window), lambda: self._source.changes(window), _changes
        )

    def find_traces(
        self, service: str, window: Window, min_seconds: float, errors_only: bool
    ) -> list[TraceMatch]:
        arguments = {
            "service": service,
            "min_seconds": min_seconds,
            "errors_only": errors_only,
            **_window(window),
        }
        return self._ask(
            "find_traces",
            arguments,
            lambda: self._source.find_traces(service, window, min_seconds, errors_only),
            _matches,
        )

    def trace(self, trace_id: str) -> list[Span]:
        return self._ask(
            "trace",
            {"trace_id": trace_id},
            lambda: self._source.trace(trace_id),
            _spans,
        )

    def save(self, path: Path, anchor: datetime, as_of: datetime, alert: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        snapshot = {
            "format": FORMAT,
            "anchor": anchor.isoformat(),
            "as_of": as_of.isoformat(),
            "alert": alert,
            "calls": self.calls,
        }
        path.write_text(json.dumps(snapshot, indent=1, sort_keys=True))

    def _ask(self, method, arguments, ask, codec):
        # A failure is part of the incident too: a replay fails the same way
        try:
            answer = ask()
        except SourceError as error:
            self.calls.append(
                {"method": method, "arguments": arguments, "error": str(error)}
            )
            raise
        self.calls.append(
            {"method": method, "arguments": arguments, "answer": codec.save(answer)}
        )
        return answer


class Snapshot:
    def __init__(self, path: Path):
        data = json.loads(path.read_text())
        if data.get("format") != FORMAT:
            raise ValueError(
                f"{path} is snapshot format {data.get('format')}, not {FORMAT}"
            )
        self.anchor = datetime.fromisoformat(data["anchor"])
        self.as_of = datetime.fromisoformat(data["as_of"])
        self.alert = data["alert"]
        self._calls = {
            _key(call["method"], call["arguments"]): call for call in data["calls"]
        }

    def metric(self, query: str, window: Window) -> list[Series]:
        return self._answer("metric", {"query": query, **_window(window)}, _series)

    def logs(self, service: str, window: Window, level: str, contains: str) -> Logs:
        return self._answer(
            "logs",
            {
                "service": service,
                "level": level,
                "contains": contains,
                **_window(window),
            },
            _logs,
        )

    def changes(self, window: Window) -> list[ChangeRecord]:
        return self._answer("changes", _window(window), _changes)

    def find_traces(
        self, service: str, window: Window, min_seconds: float, errors_only: bool
    ) -> list[TraceMatch]:
        arguments = {
            "service": service,
            "min_seconds": min_seconds,
            "errors_only": errors_only,
            **_window(window),
        }
        return self._answer("find_traces", arguments, _matches)

    def trace(self, trace_id: str) -> list[Span]:
        return self._answer("trace", {"trace_id": trace_id}, _spans)

    def _answer(self, method, arguments, codec):
        call = self._calls.get(_key(method, arguments))
        if call is None:
            raise SourceError(
                f"this snapshot holds no answer to that question ({method})"
            )
        if "error" in call:
            raise SourceError(call["error"])
        return codec.load(call["answer"])


def _key(method: str, arguments: dict) -> str:
    return method + json.dumps(arguments, sort_keys=True)


def _window(window: Window) -> dict:
    return {"start": window.start.isoformat(), "end": window.end.isoformat()}


class _Codec:
    """Turns one kind of answer into JSON and back."""

    def __init__(self, save, load):
        self.save, self.load = save, load


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text)


_series = _Codec(
    lambda answer: [
        {
            "labels": one.labels,
            "points": [[time.isoformat(), value] for time, value in one.points],
        }
        for one in answer
    ],
    lambda saved: [
        Series(one["labels"], [(_time(time), value) for time, value in one["points"]])
        for one in saved
    ],
)


def _line_to_json(line: LogLine) -> dict:
    return {**line.__dict__, "time": line.time.isoformat()}


_logs = _Codec(
    lambda answer: {
        "total": answer.total,
        "lines": [_line_to_json(line) for line in answer.lines],
    },
    lambda saved: Logs(
        [LogLine(**{**line, "time": _time(line["time"])}) for line in saved["lines"]],
        saved["total"],
    ),
)

_changes = _Codec(
    lambda answer: [
        {**record.__dict__, "time": record.time.isoformat()} for record in answer
    ],
    lambda saved: [
        ChangeRecord(**{**record, "time": _time(record["time"])}) for record in saved
    ],
)

_matches = _Codec(
    lambda answer: [
        {**match.__dict__, "start": match.start.isoformat()} for match in answer
    ],
    lambda saved: [
        TraceMatch(**{**match, "start": _time(match["start"])}) for match in saved
    ],
)

_spans = _Codec(
    lambda answer: [
        {**span.__dict__, "start": span.start.isoformat()} for span in answer
    ],
    lambda saved: [Span(**{**span, "start": _time(span["start"])}) for span in saved],
)
