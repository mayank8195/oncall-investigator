"""The investigator from the command line (PROJECT.md 4E).

    uv run --env-file ../.env python -m app investigate --alert alert.json
    uv run python -m app capture --alert alert.json --as-of TIME --out x.json.gz
                                              save an incident's telemetry
    uv run --env-file ../.env python -m app investigate --snapshot x.json.gz
                                              investigate it from the file
    uv run python -m app runs                 recent investigations and their cost

The alert file is one alert as Alertmanager sends it (labels, annotations,
startsAt), or a report from a person: {"report": "...", "startsAt": "..."}.
Events are printed as they happen, then the report. Every investigation
is kept in the store (app/store.py), with its events and costs.
"""

import argparse
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app import config
from app.agent import DEFAULT_LIMITS, Limits, investigate
from app.live import LiveSource
from app.model import Anthropic
from app.redaction import Redactor
from app.snapshot import Snapshot, capture, longest_gap, save
from app.store import Store
from app.tools import Investigation

# How long after a moment all its telemetry has arrived: metrics are pushed
# and scraped every 15 s, and logs and traces are sent in batches
ARRIVAL = timedelta(seconds=40)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("investigate", help="investigate one alert")
    run.add_argument("--alert", type=Path, help="default: the snapshot's")
    run.add_argument(
        "--snapshot", type=Path, help="answer from this snapshot, not the live system"
    )
    run.add_argument(
        "--as-of", help="the moment to look from (default: now, or the snapshot's)"
    )
    run.add_argument("--steps", type=int, default=DEFAULT_LIMITS.steps)
    keep = commands.add_parser("capture", help="save an incident's telemetry")
    keep.add_argument("--alert", type=Path, required=True)
    keep.add_argument("--as-of", help="the moment to look from (default: now)")
    keep.add_argument("--out", type=Path, required=True)
    commands.add_parser("runs", help="list recent investigations")
    arguments = parser.parse_args()
    if arguments.command == "capture":
        _capture(arguments)
        return
    store = Store(config.INVESTIGATIONS_DB)
    if arguments.command == "runs":
        for found in store.investigations():
            report = found.get("report") or {}
            cause = report.get("root_cause", {})
            print(
                f"{found['id']}  {found['started'][:19]}  {found['status']:7}  {found.get('ended') or '':10}"
                f"  {report.get('status', ''):12} {cause.get('owner', '')}/{cause.get('failure_mode', '')}"
                f"  {found.get('steps') or 0:>2} steps  ${found.get('cost_usd') or 0:.4f}"
            )
        return

    if not (arguments.alert or arguments.snapshot):
        parser.error("give an --alert, a --snapshot, or both")
    if arguments.snapshot:
        source = Snapshot(arguments.snapshot)
        as_of = source.as_of
    else:
        source = LiveSource()
        as_of = datetime.now(UTC)
    if arguments.as_of:
        as_of = datetime.fromisoformat(arguments.as_of)
    if arguments.alert:
        trigger = json.loads(arguments.alert.read_text())
    else:
        trigger = source.trigger
    anchor = datetime.fromisoformat(trigger["startsAt"])

    model = Anthropic(
        name=config.MODEL,
        effort=config.EFFORT,
        record_to=Path(config.RECORD_RESPONSES) if config.RECORD_RESPONSES else None,
    )
    investigation = store.start(
        trigger,
        anchor,
        as_of,
        model.provider,
        model.name,
        str(arguments.snapshot or "live"),
    )
    keep = store.recorder(investigation, model.name)

    def emit(kind: str, data: dict) -> None:
        keep(kind, data)
        shown = {key: value for key, value in data.items() if key != "text"}
        if kind in ("agent.message", "agent.thinking"):
            shown = data["text"]
        elif kind == "tool.result":
            shown = f"{data['name']}: {data.get('summary', '')} ({data.get('chars', 0)} chars{', ERROR' if data['error'] else ''})"
        print(f"[{kind}] {shown}", file=sys.stderr, flush=True)

    outcome = investigate(
        model,
        Investigation(source, anchor, as_of),
        trigger,
        Redactor(config.REDACTION_KEY.encode()),
        emit,
        Limits(steps=arguments.steps),
    )
    store.finish(
        investigation,
        outcome.ended,
        outcome.report.model_dump(),
        outcome.steps,
        outcome.seconds,
    )
    print(
        json.dumps(
            {
                "id": investigation,
                "cost_usd": store.investigation(investigation)["cost_usd"],
                "ended": outcome.ended,
                "steps": outcome.steps,
                "usage": outcome.usage.__dict__,
                "seconds": round(outcome.seconds, 1),
                "report": outcome.report.model_dump(),
            },
            indent=2,
        )
    )


def _capture(arguments: argparse.Namespace) -> None:
    trigger = json.loads(arguments.alert.read_text())
    as_of = (
        datetime.fromisoformat(arguments.as_of)
        if arguments.as_of
        else datetime.now(UTC)
    )
    time.sleep(max(0, (as_of + ARRIVAL - datetime.now(UTC)).total_seconds()))
    started = time.monotonic()
    snapshot = capture(
        LiveSource(), trigger, datetime.fromisoformat(trigger["startsAt"]), as_of
    )
    save(snapshot, arguments.out)
    print(
        json.dumps(
            {
                "seconds": round(time.monotonic() - started, 1),
                "bytes": arguments.out.stat().st_size,
                "longest_gap_seconds": longest_gap(snapshot),
                "series": sum(len(found) for found in snapshot["metrics"].values()),
                "lines": {
                    service: len(lines) for service, lines in snapshot["logs"].items()
                },
                "requests": {
                    service: len(found)
                    for service, found in snapshot["requests"].items()
                },
                "traces": len(snapshot["traces"]),
                "changes": len(snapshot["changes"]),
            }
        )
    )


if __name__ == "__main__":
    main()
