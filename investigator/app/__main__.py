"""The investigator from the command line (PROJECT.md 4E).

    uv run --env-file ../.env python -m app investigate --alert alert.json
    ... --record ../evals/snapshots/x.json   save every answer as a snapshot
    ... --snapshot ../evals/snapshots/x.json  answer from a snapshot instead

The alert file is one alert as Alertmanager sends it (labels, annotations,
startsAt), or a report from a person: {"report": "...", "startsAt": "..."}.
Events are printed as they happen, then the report.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from app import config
from app.agent import DEFAULT_LIMITS, Limits, investigate
from app.live import LiveSource
from app.model import Anthropic
from app.redaction import Redactor
from app.snapshot import Recorder, Snapshot
from app.tools import Investigation


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("investigate", help="investigate one alert")
    run.add_argument("--alert", type=Path, required=True)
    run.add_argument(
        "--snapshot", type=Path, help="answer from this snapshot, not the live system"
    )
    run.add_argument(
        "--record", type=Path, help="save every answer to this snapshot file"
    )
    run.add_argument(
        "--as-of", help="the moment to look from (default: now, or the snapshot's)"
    )
    run.add_argument("--steps", type=int, default=DEFAULT_LIMITS.steps)
    arguments = parser.parse_args()

    trigger = json.loads(arguments.alert.read_text())
    anchor = datetime.fromisoformat(trigger["startsAt"])
    if arguments.snapshot:
        source = Snapshot(arguments.snapshot)
        as_of = source.as_of
    else:
        source = LiveSource()
        as_of = datetime.now(UTC)
    if arguments.as_of:
        as_of = datetime.fromisoformat(arguments.as_of)
    if arguments.record:
        source = Recorder(source)

    def emit(kind: str, data: dict) -> None:
        shown = {key: value for key, value in data.items() if key != "text"}
        if kind in ("agent.message", "agent.thinking"):
            shown = data["text"]
        elif kind == "tool.result":
            shown = f"{data['name']}: {data.get('summary', '')} ({data.get('chars', 0)} chars{', ERROR' if data['error'] else ''})"
        print(f"[{kind}] {shown}", file=sys.stderr, flush=True)

    outcome = investigate(
        Anthropic(
            name=config.MODEL,
            effort=config.EFFORT,
            record_to=Path(config.RECORD_RESPONSES)
            if config.RECORD_RESPONSES
            else None,
        ),
        Investigation(source, anchor, as_of),
        trigger,
        Redactor(config.REDACTION_KEY.encode()),
        emit,
        Limits(steps=arguments.steps),
    )
    if arguments.record:
        source.save(arguments.record, anchor, as_of, trigger)
    print(
        json.dumps(
            {
                "ended": outcome.ended,
                "steps": outcome.steps,
                "usage": outcome.usage.__dict__,
                "seconds": round(outcome.seconds, 1),
                "report": outcome.report.model_dump(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
