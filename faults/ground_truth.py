"""The ground truth: what was injected, with which settings, and when it started and ended.

One JSON object per line in faults/data/ground-truth.jsonl, only ever appended to.
An incident is one "inject" line and, once the fault is off, one "end" line with
the same incident ID. The benchmark scores the agent's reports against this file;
the agent's tools have no way to read it (D54).
"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

PATH = Path(__file__).resolve().parent / "data" / "ground-truth.jsonl"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def append(record: dict, path: Path = PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as file:
        file.write(json.dumps(record) + "\n")


def read(path: Path = PATH) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def open_incidents(records: list[dict]) -> list[str]:
    """Incidents injected and not yet ended, oldest first."""
    ended = {record["incident"] for record in records if record["event"] == "end"}
    return [
        record["incident"]
        for record in records
        if record["event"] == "inject" and record["incident"] not in ended
    ]


def start(details: dict, path: Path = PATH) -> str:
    """Record an incident before anything is broken. Returns its new ID."""
    incident = uuid.uuid4().hex[:12]
    append({"time": now(), "event": "inject", "incident": incident, **details}, path)
    return incident


def end(incident: str, how: str, path: Path = PATH) -> None:
    """Record that an incident's fault is off: "duration over", "interrupted", "reset", ..."""
    append({"time": now(), "event": "end", "incident": incident, "how": how}, path)
