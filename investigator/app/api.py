"""The investigator's HTTP API (PROJECT.md Appendix C, 4E, 4F).

    POST /webhooks/alertmanager        an alert starts an investigation
    POST /investigations               start one by hand
    GET  /investigations               the latest
    GET  /investigations/{id}          one, with its report
    GET  /investigations/{id}/events   its events as they happen (server-sent events)
    POST /investigations/{id}/feedback was the diagnosis right?

Only alerts about symptoms start an investigation (severity "critical",
D50), one per incident: a group's repeat notifications for the same firing (same
start) and its "resolved" message start nothing, nor does another group's
alert within 5 minutes of the last one, since one incident fires several
groups (D75, D87). Every investigation costs money, so
none starts once today's spend reaches the daily budget.

Investigations run in their own threads; the API answers at once with the
new investigation's ID, and the page follows it through its events.

Run in Compose with `uvicorn --factory app.api:create`.
"""

import json
import logging
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import config
from app.agent import DEFAULT_LIMITS, Limits, investigate
from app.model import Model
from app.redaction import Redactor
from app.source import Source
from app.store import Store
from app.tools import Investigation

logger = logging.getLogger("investigator")

# One incident fires several alert groups (errors at the gateway, latency at
# orders...), a minute or two apart: any alert this soon after the last
# alert-started investigation belongs to the same incident (D87)
SAME_INCIDENT_ANY_GROUP = timedelta(minutes=5)
# How often the event stream looks for new events, and sends a comment so
# proxies don't close a quiet connection
POLL_SECONDS = 0.5
KEEP_ALIVE_SECONDS = 15


@dataclass
class Runner:
    """Starts investigations and runs them in the background."""

    store: Store
    source: Source
    model: Model
    redactor: Redactor
    executor: Executor
    budget_usd: float
    limits: Limits = DEFAULT_LIMITS
    now: Callable[[], datetime] = lambda: datetime.now(UTC)

    def over_budget(self) -> bool:
        midnight = self.now().replace(hour=0, minute=0, second=0, microsecond=0)
        return self.store.spent_since(midnight) >= self.budget_usd

    def start(
        self, trigger: dict, anchor: datetime, group_key: str | None = None
    ) -> str:
        as_of = self.now()
        investigation = self.store.start(
            trigger,
            anchor,
            as_of,
            self.model.provider,
            self.model.name,
            "live",
            group_key,
            started=as_of,
        )
        self.executor.submit(self._run, investigation, trigger, anchor, as_of)
        return investigation

    def _run(
        self, investigation: str, trigger: dict, anchor: datetime, as_of: datetime
    ) -> None:
        try:
            outcome = investigate(
                self.model,
                Investigation(self.source, anchor, as_of),
                trigger,
                self.redactor,
                self.store.recorder(investigation, self.model.name),
                self.limits,
            )
            self.store.finish(
                investigation,
                outcome.ended,
                outcome.report.model_dump(),
                outcome.steps,
                outcome.seconds,
            )
        except Exception:
            # The loop ends every failure in a report; this is the store failing
            logger.exception("investigation %s could not be recorded", investigation)


class ManualStart(BaseModel):
    trigger: dict  # an alert as Alertmanager sends it, or {"report": "..."}
    started_at: datetime | None = None  # when the problem began; default: now


class Feedback(BaseModel):
    correct: bool
    note: str = ""


def build(runner: Runner) -> FastAPI:
    app = FastAPI(title="Investigator")
    store = runner.store

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/webhooks/alertmanager")
    def alertmanager(payload: dict) -> dict:
        # Always a 200: anything else makes Alertmanager send it again
        if payload.get("status") != "firing":
            return {"started": None, "reason": "not firing"}
        alerts = [
            alert
            for alert in payload.get("alerts", [])
            if alert.get("status") == "firing"
            and alert.get("labels", {}).get("severity") == "critical"
        ]
        if not alerts:
            return {"started": None, "reason": "no symptom alert"}
        group = payload.get("groupKey", "")
        alert = min(alerts, key=lambda one: one["startsAt"])
        # A repeat notification for the same firing carries the same start;
        # a new incident in the same group starts later (D87)
        latest = store.latest_for_group(group)
        if latest and latest["trigger"].get("startsAt") == alert["startsAt"]:
            return {
                "started": None,
                "reason": f"already investigated as {latest['id']}",
            }
        recent = store.latest_from_alert()
        if (
            recent
            and runner.now() - datetime.fromisoformat(recent["started"])
            < SAME_INCIDENT_ANY_GROUP
        ):
            return {
                "started": None,
                "reason": f"part of the incident investigated as {recent['id']}",
            }
        if runner.over_budget():
            logger.warning("alert %s not investigated: today's budget is spent", group)
            return {"started": None, "reason": "today's budget is spent"}
        trigger = {
            key: alert[key]
            for key in ("labels", "annotations", "startsAt")
            if key in alert
        }
        investigation = runner.start(
            trigger, datetime.fromisoformat(alert["startsAt"]), group
        )
        return {"started": investigation}

    @app.post("/investigations", status_code=202)
    def start(request: ManualStart) -> dict:
        if runner.over_budget():
            raise HTTPException(429, "today's budget is spent")
        anchor = request.started_at or runner.now()
        return {"id": runner.start(request.trigger, anchor)}

    @app.get("/investigations")
    def recent() -> list[dict]:
        return store.investigations()

    @app.get("/investigations/{investigation}")
    def one(investigation: str) -> dict:
        found = store.investigation(investigation)
        if found is None:
            raise HTTPException(404, "no such investigation")
        return found

    @app.get("/investigations/{investigation}/events")
    def events(investigation: str, last_event_id: int = Header(0)) -> StreamingResponse:
        if store.investigation(investigation) is None:
            raise HTTPException(404, "no such investigation")
        return StreamingResponse(
            _stream(store, investigation, last_event_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    @app.post("/investigations/{investigation}/feedback", status_code=204)
    def feedback(investigation: str, request: Feedback) -> None:
        if store.investigation(investigation) is None:
            raise HTTPException(404, "no such investigation")
        store.add_feedback(investigation, request.correct, request.note)

    return app


def _stream(store: Store, investigation: str, after: int) -> Iterator[str]:
    """Server-sent events: each event's sequence number as its `id`, so a
    browser that reconnects sends Last-Event-ID and gets only what it missed
    (PROJECT.md Appendix D). Ends after the report."""
    quiet_since = time.monotonic()
    while True:
        found = store.events(investigation, after)
        for event in found:
            after = event["seq"]
            yield f"id: {event['seq']}\nevent: {event['kind']}\ndata: {json.dumps(event)}\n\n"
        if any(event["kind"] == "report.ready" for event in found):
            return
        if not found and store.investigation(investigation)["status"] == "done":
            return
        if found:
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since > KEEP_ALIVE_SECONDS:
            yield ": still working\n\n"
            quiet_since = time.monotonic()
        time.sleep(POLL_SECONDS)


def create() -> FastAPI:
    """The app as Compose runs it, from the settings in app/config.py."""
    from app.live import LiveSource
    from app.model import Anthropic

    logging.basicConfig(level=logging.INFO)
    runner = Runner(
        store=Store(config.INVESTIGATIONS_DB),
        source=LiveSource(),
        model=Anthropic(
            name=config.MODEL,
            effort=config.EFFORT,
            record_to=Path(config.RECORD_RESPONSES)
            if config.RECORD_RESPONSES
            else None,
        ),
        redactor=Redactor(config.REDACTION_KEY.encode()),
        executor=ThreadPoolExecutor(max_workers=config.PARALLEL_INVESTIGATIONS),
        budget_usd=config.DAILY_BUDGET_USD,
    )
    return build(runner)
