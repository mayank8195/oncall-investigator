"""A snapshot must answer every question the tools can ask as the live source would."""

import gzip
import json
import random
from datetime import timedelta

import pytest

from app import tools
from app.metrics import CATALOG
from app.snapshot import (
    SERVICES,
    Snapshot,
    capture,
    longest_gap,
    reachable,
    save,
)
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
from app.tools import Investigation
from tests.fakes import ALERT, AS_OF

TRIGGER = {"labels": {"alertname": "HighLatency"}, "startsAt": ALERT.isoformat()}


class System:
    """A made-up system with a history: it answers any question, as the live source does."""

    def __init__(self):
        rng = random.Random(7)
        seconds = [rng.uniform(-4000, 295) for _ in range(6000)]
        self.requests = {
            service: [
                TraceMatch(
                    trace_id=f"{rng.getrandbits(128):032x}",
                    start=ALERT + timedelta(seconds=at),
                    root="gateway: GET /orders",
                    span="GET /orders",
                    duration=round(rng.expovariate(4), 3),
                    error=rng.random() < 0.05,
                )
                for at in seconds
            ]
            for service in SERVICES
        }
        self.lines = {
            service: [
                LogLine(
                    time=match.start + timedelta(milliseconds=3),
                    level=rng.choice(LEVELS[1:]),
                    logger="app",
                    message=f"{rng.choice(['Pool busy', 'bank slow', 'done'])} order {rng.randint(1000, 9999)}",
                    version="1.0.0",
                    trace_id=match.trace_id,
                    exception_type="",
                    exception_message="",
                    stack="",
                )
                for match in matches
            ]
            for service, matches in self.requests.items()
        }

    def metric(self, query, window):
        points, time = [], window.start
        while time <= window.end:
            points.append((time, (hash(query) % 97) + time.minute / 7))
            time += timedelta(seconds=15)
        # A series that started ten minutes before the alert
        late = [point for point in points if point[0] >= ALERT - timedelta(minutes=10)]
        return [Series({"route": "a"}, points)] + (
            [Series({"route": "b"}, late)] if late else []
        )

    def every_line(self, service, window):
        return sorted(
            (
                line
                for line in self.lines[service]
                if window.start <= line.time < window.end
            ),
            key=lambda line: (line.time, line.message),
        )

    def logs(self, service, window, level, contains):
        lines = [
            line
            for line in self.every_line(service, window)
            if LEVELS.index(line.level) >= LEVELS.index(level)
            and contains.lower() in line.message.lower()
        ]
        return Logs(sample(lines, window), len(lines))

    def changes(self, window):
        records = [
            ChangeRecord(
                ALERT + timedelta(minutes=at), "orders", "exit", {"exit_code": 137}
            )
            for at in (-170, -40, -2)
        ]
        return [one for one in records if window.start <= one.time <= window.end]

    def every_request(self, service, window):
        return [
            match
            for match in self.requests[service]
            if window.start <= match.start < window.end
        ]

    def find_traces(self, service, window, min_seconds, errors_only):
        return latest_matches(
            [
                match
                for match in self.every_request(service, window)
                if match.duration >= min_seconds and (match.error or not errors_only)
            ]
        )

    def trace(self, trace_id):
        return [Span(trace_id[:16], "", "gateway", "GET /orders", ALERT, 0.5, "", {})]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    live = System()
    path = tmp_path_factory.mktemp("snapshots") / "incident.json.gz"
    save(capture(live, TRIGGER, ALERT, AS_OF), path)
    return (
        Investigation(live, ALERT, AS_OF),
        Investigation(Snapshot(path), ALERT, AS_OF),
    )


def questions():
    rng = random.Random(1)

    def window(reach):
        start = rng.randint(-reach, 3)
        return {"start_minutes": start, "end_minutes": rng.randint(start + 1, 20)}

    for _ in range(60):
        metric = rng.choice(sorted(CATALOG))
        target = rng.choice(sorted(CATALOG[metric].targets))
        yield "query_metric", {"metric": metric, "target": target, **window(180)}
        yield (
            "search_logs",
            {
                "service": rng.choice(SERVICES),
                "level": rng.choice(["info", "warn", "error"]),
                "contains": rng.choice(["", "", "pool", "BANK"]),
                **window(60),
            },
        )
        yield (
            "find_traces",
            {
                "service": rng.choice(SERVICES),
                "min_seconds": rng.choice([0, 0.05, 0.3, 1, 1.5]),
                "errors_only": rng.random() < 0.4,
                **window(40),
            },
        )
        yield "list_changes", window(180)


def test_any_question_gets_the_same_text_as_from_the_live_system(both):
    live, snapshot = both
    for name, arguments in questions():
        expected = tools.run(live, name, arguments)
        assert tools.run(snapshot, name, arguments) == expected, (name, arguments)
        assert not expected.error


def test_requests_shown_by_logs_and_searches_can_be_opened(both):
    _, snapshot = both
    for name, arguments in questions():
        if name not in ("search_logs", "find_traces") or arguments.get("contains"):
            continue
        for word in tools.run(snapshot, name, arguments).text.split():
            if len(word) == 32 and "-" not in word:
                opened = tools.run(snapshot, "get_trace", {"trace_id": word})
                assert not opened.error, (name, arguments, word)


def test_a_question_past_its_reach_is_refused_with_how_far_it_can_go(both):
    _, snapshot = both
    outcome = tools.run(
        snapshot, "search_logs", {"service": "payments", "start_minutes": -90}
    )
    assert outcome.error and "60 minutes before the alert" in outcome.text
    # Nothing tells the agent that it reads a file, not the live system
    assert "snapshot" not in outcome.text


def test_only_requests_a_search_could_return_are_kept():
    start = Window.around(ALERT, 0, 1).start
    requests = [
        TraceMatch(
            f"{n:032x}", start + timedelta(milliseconds=50 * n), "", "", 0.1, False
        )
        for n in range(1000)
    ]
    # All equally slow: only the latest can ever be returned
    assert len(reachable(requests)) == TRACES_FOUND
    # An early slow one and an early failed one can, by their filters
    requests[3] = TraceMatch("a" * 32, start, "", "", 2.0, False)
    requests[4] = TraceMatch("b" * 32, start, "", "", 0.05, True)
    kept = {match.trace_id for match in reachable(requests)}
    assert {"a" * 32, "b" * 32} <= kept and len(kept) == TRACES_FOUND + 2


def test_a_hole_in_the_telemetry_is_measured():
    snapshot = capture(System(), TRIGGER, ALERT, AS_OF)
    assert longest_gap(snapshot) <= 15
    query = CATALOG["cpu_cores"].query("postgres")
    for one in snapshot["metrics"][query]:
        # Nothing between 10 and 5 minutes before the alert
        one["points"] = [
            point
            for point in one["points"]
            if not -600_000 <= point[0] - ALERT.timestamp() * 1000 <= -300_000
        ]
    assert longest_gap(snapshot) == 330


def test_a_backend_that_fails_stops_the_capture():
    class Broken(System):
        def changes(self, window):
            raise SourceError("Loki did not answer")

    with pytest.raises(SourceError):
        capture(Broken(), TRIGGER, ALERT, AS_OF)


def test_a_snapshot_in_another_format_is_refused(tmp_path):
    path = tmp_path / "old.json.gz"
    with gzip.open(path, "wt") as file:
        json.dump({"format": 1}, file)
    with pytest.raises(ValueError, match="format 1"):
        Snapshot(path)
