"""Investigations kept in SQLite: runs, their events, model calls and tool calls (D72).

The events table is the transcript: every event of an investigation, in
order, never changed once written. The live page reads it as it grows, a
recorded investigation is replayed from it, and the public demo exports it
(PROJECT.md Appendix D). The model-call and tool-call tables hold the
numbers that cost and latency questions need, written from the same events.

SQLite, a file of its own: the investigator shares nothing with the system
it investigates, so a Postgres fault can't break it (PROJECT.md 3.3).
WAL mode lets the page read while an investigation writes.
"""

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.model import Usage
from app.prices import cost

SCHEMA = """
CREATE TABLE IF NOT EXISTS investigations (
    id TEXT PRIMARY KEY,
    started TEXT NOT NULL,
    trigger TEXT NOT NULL,          -- the alert or report, as JSON
    anchor TEXT NOT NULL,
    as_of TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    source TEXT NOT NULL,           -- live, or the snapshot it read
    group_key TEXT,                 -- Alertmanager's group, when an alert started it
    status TEXT NOT NULL,           -- running, done
    ended TEXT,                     -- report, steps, tokens, seconds, error ...
    report TEXT,                    -- as JSON
    steps INTEGER,
    cost_usd REAL,
    seconds REAL
);
CREATE TABLE IF NOT EXISTS events (
    investigation TEXT NOT NULL REFERENCES investigations(id),
    seq INTEGER NOT NULL,
    time TEXT NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL,             -- as JSON
    PRIMARY KEY (investigation, seq)
);
CREATE TABLE IF NOT EXISTS model_calls (
    investigation TEXT NOT NULL REFERENCES investigations(id),
    step INTEGER NOT NULL,
    input INTEGER, output INTEGER, cache_read INTEGER, cache_write INTEGER, thinking INTEGER,
    seconds REAL,
    stop TEXT,
    request_id TEXT,
    cost_usd REAL,
    PRIMARY KEY (investigation, step)
);
CREATE TABLE IF NOT EXISTS feedback (
    investigation TEXT NOT NULL REFERENCES investigations(id),
    time TEXT NOT NULL,
    correct INTEGER NOT NULL,       -- 1: the diagnosis was right
    note TEXT
);
CREATE TABLE IF NOT EXISTS tool_calls (
    investigation TEXT NOT NULL REFERENCES investigations(id),
    call_id TEXT NOT NULL,
    name TEXT NOT NULL,
    arguments TEXT,                 -- as JSON
    chars INTEGER,
    seconds REAL,
    error INTEGER,
    PRIMARY KEY (investigation, call_id)
);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # One connection per use: investigations run in their own threads
        # (piece 8), and a connection must stay in the thread that opened it
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def start(
        self,
        trigger: dict,
        anchor: datetime,
        as_of: datetime,
        provider: str,
        model: str,
        source: str,
        group_key: str | None = None,
        started: datetime | None = None,
    ) -> str:
        """`started` defaults to the clock; the API passes its own, so that
        comparing start times (one investigation per alert group) uses one clock."""
        investigation = uuid.uuid4().hex[:12]
        with self._connect() as db:
            db.execute(
                "INSERT INTO investigations"
                " (id, started, trigger, anchor, as_of, provider, model, source, group_key, status)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'running')",
                (
                    investigation,
                    (started or datetime.now(UTC)).isoformat(),
                    json.dumps(trigger),
                    anchor.isoformat(),
                    as_of.isoformat(),
                    provider,
                    model,
                    source,
                    group_key,
                ),
            )
        return investigation

    def latest_for_group(self, group_key: str) -> dict | None:
        """The newest investigation an alert group started, if any."""
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM investigations WHERE group_key = ? ORDER BY started DESC LIMIT 1",
                (group_key,),
            ).fetchone()
        return _row(row) if row else None

    def latest_from_alert(self) -> dict | None:
        """The newest investigation any alert started."""
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM investigations WHERE group_key IS NOT NULL ORDER BY started DESC LIMIT 1"
            ).fetchone()
        return _row(row) if row else None

    def spent_since(self, since: datetime) -> float:
        """Dollars spent on model calls by investigations started since then,
        finished or still running."""
        with self._connect() as db:
            (spent,) = db.execute(
                "SELECT COALESCE(SUM(m.cost_usd), 0) FROM model_calls m"
                " JOIN investigations i ON i.id = m.investigation WHERE i.started >= ?",
                (since.isoformat(),),
            ).fetchone()
        return spent

    def add_feedback(self, investigation: str, correct: bool, note: str) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO feedback VALUES (?, ?, ?, ?)",
                (investigation, _now(), int(correct), note),
            )

    def recorder(self, investigation: str, model: str):
        """An `emit` for the agent loop: every event appended in order, and the
        model-call and tool-call rows written from them."""
        seq = 0
        steps = 0
        called: dict[str, dict] = {}

        def emit(kind: str, data: dict) -> None:
            nonlocal seq, steps
            seq += 1
            if kind == "usage":
                steps += 1
                step = Usage(**data["step"])
                data = {
                    **data,
                    "cost_usd": cost(model, step),
                    "total_cost_usd": cost(model, Usage(**data["total"])),
                }
            with self._connect() as db:
                db.execute(
                    "INSERT INTO events (investigation, seq, time, kind, data) VALUES (?, ?, ?, ?, ?)",
                    (investigation, seq, _now(), kind, json.dumps(data, default=str)),
                )
                if kind == "usage":
                    db.execute(
                        "INSERT INTO model_calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            investigation,
                            steps,
                            step.input,
                            step.output,
                            step.cache_read,
                            step.cache_write,
                            step.thinking,
                            data["seconds"],
                            data["stop"],
                            data["request_id"],
                            data["cost_usd"],
                        ),
                    )
                elif kind == "tool.called":
                    called[data["id"]] = data
                elif kind == "tool.result":
                    db.execute(
                        "INSERT INTO tool_calls VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            investigation,
                            data["id"],
                            data["name"],
                            json.dumps(called.get(data["id"], {}).get("arguments", {})),
                            data.get("chars", len(data.get("text", ""))),
                            data.get("seconds"),
                            int(data["error"]),
                        ),
                    )

        return emit

    def finish(
        self, investigation: str, ended: str, report: dict, steps: int, seconds: float
    ) -> None:
        with self._connect() as db:
            (total,) = db.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) FROM model_calls WHERE investigation = ?",
                (investigation,),
            ).fetchone()
            db.execute(
                "UPDATE investigations SET status = 'done', ended = ?, report = ?, steps = ?, cost_usd = ?, seconds = ?"
                " WHERE id = ?",
                (ended, json.dumps(report), steps, total, seconds, investigation),
            )

    def investigation(self, investigation: str) -> dict | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM investigations WHERE id = ?", (investigation,)
            ).fetchone()
        return _row(row) if row else None

    def investigations(self, limit: int = 50) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM investigations ORDER BY started DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row(row) for row in rows]

    def events(self, investigation: str, after: int = 0) -> list[dict]:
        """Events after sequence number `after`, in order: a page that
        reconnects asks only for what it missed."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT seq, time, kind, data FROM events WHERE investigation = ? AND seq > ? ORDER BY seq",
                (investigation, after),
            ).fetchall()
        return [
            {
                "seq": row["seq"],
                "time": row["time"],
                "kind": row["kind"],
                "data": json.loads(row["data"]),
            }
            for row in rows
        ]


def _row(row: sqlite3.Row) -> dict:
    found = dict(row)
    for key in ("trigger", "report"):
        if found.get(key):
            found[key] = json.loads(found[key])
    return found


def _now() -> str:
    return datetime.now(UTC).isoformat()
