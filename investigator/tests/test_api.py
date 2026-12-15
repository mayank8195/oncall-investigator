"""The API: what starts an investigation, and how a page follows one."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api import Runner, build
from app.redaction import Redactor
from app.store import Store
from tests.fakes import FakeSource
from tests.test_agent import REPORT, Scripted, turn

NOW = datetime(2026, 12, 11, 9, 35, tzinfo=UTC)


class Inline:
    """Runs an investigation at once, so a test sees it finished."""

    def submit(self, function, *arguments):
        function(*arguments)


def alert(severity="critical", status="firing", starts="2026-12-11T09:30:00Z"):
    return {
        "status": status,
        "labels": {"alertname": "HighLatency", "job": "payments", "severity": severity},
        "annotations": {"summary": "payments: p95 latency 2.4s"},
        "startsAt": starts,
        "fingerprint": "abc",
    }


def webhook(
    *alerts, status="firing", group='{}:{alertname="HighLatency", job="payments"}'
):
    return {"version": "4", "status": status, "groupKey": group, "alerts": list(alerts)}


@pytest.fixture
def setup(tmp_path):
    model = Scripted([turn(("list_changes", {})), turn(("submit_report", REPORT))] * 5)
    model.name = "claude-haiku-5-5"
    clock = {"now": NOW}
    runner = Runner(
        store=Store(tmp_path / "investigations.db"),
        source=FakeSource(),
        model=model,
        redactor=Redactor(b"k"),
        executor=Inline(),
        budget_usd=0.50,
        now=lambda: clock["now"],
    )
    return TestClient(build(runner)), runner, clock


def test_a_symptom_alert_starts_an_investigation(setup):
    client, _, _ = setup
    answer = client.post("/webhooks/alertmanager", json=webhook(alert())).json()
    found = client.get(f"/investigations/{answer['started']}").json()
    assert found["status"] == "done" and found["ended"] == "report"
    assert found["report"]["root_cause"]["owner"] == "bank-api"
    # The alert's start is the anchor; the moment it arrived is "as of"
    assert found["anchor"] == "2026-12-11T09:30:00+00:00"
    assert found["as_of"] == NOW.isoformat()


@pytest.mark.parametrize(
    "payload, reason",
    [
        (webhook(alert(status="resolved"), status="resolved"), "not firing"),
        (webhook(alert(severity="warning")), "no symptom alert"),
    ],
)
def test_resolved_and_warning_alerts_start_nothing(setup, payload, reason):
    client, _, _ = setup
    assert client.post("/webhooks/alertmanager", json=payload).json() == {
        "started": None,
        "reason": reason,
    }
    assert client.get("/investigations").json() == []


def test_one_investigation_per_incident(setup):
    client, _, clock = setup
    first = client.post("/webhooks/alertmanager", json=webhook(alert())).json()
    # Alertmanager's next notification for the same firing (same start)
    clock["now"] = NOW + timedelta(minutes=20)
    again = client.post("/webhooks/alertmanager", json=webhook(alert())).json()
    assert again == {
        "started": None,
        "reason": f"already investigated as {first['started']}",
    }
    # Another group a minute after the first: the same incident, firing at
    # another service
    clock["now"] = NOW + timedelta(minutes=1)
    same = client.post(
        "/webhooks/alertmanager", json=webhook(alert(), group="other")
    ).json()
    assert same["started"] is None
    assert same["reason"].startswith("part of the incident")
    # The same group firing again later, with a new start: a new incident,
    # even within the half hour another fault often fires the same group
    clock["now"] = NOW + timedelta(minutes=25)
    new = client.post(
        "/webhooks/alertmanager", json=webhook(alert(starts="2026-12-11T09:54:00Z"))
    ).json()
    assert new["started"]


def test_nothing_starts_once_the_budget_is_spent(setup):
    client, runner, _ = setup
    runner.budget_usd = 0.0
    assert (
        client.post("/webhooks/alertmanager", json=webhook(alert())).json()["reason"]
        == "today's budget is spent"
    )
    assert (
        client.post("/investigations", json={"trigger": {"report": "slow"}}).status_code
        == 429
    )


def test_an_investigation_by_hand(setup):
    client, _, _ = setup
    answer = client.post(
        "/investigations",
        json={
            "trigger": {"report": "Customers report that the shop is slow."},
            "started_at": "2026-12-11T09:30:00Z",
        },
    )
    assert answer.status_code == 202
    found = client.get(f"/investigations/{answer.json()['id']}").json()
    assert found["trigger"] == {"report": "Customers report that the shop is slow."}
    assert [one["id"] for one in client.get("/investigations").json()] == [found["id"]]


def parse(stream: str) -> list[dict]:
    events = []
    for block in stream.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in block.splitlines()
            if not line.startswith(":")
        )
        events.append(fields)
    return events


def test_the_event_stream_sends_every_event_then_ends(setup):
    client, _, _ = setup
    investigation = client.post("/webhooks/alertmanager", json=webhook(alert())).json()[
        "started"
    ]
    response = client.get(f"/investigations/{investigation}/events")
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse(response.text)
    assert (
        events[0]["event"] == "investigation.started"
        and events[-1]["event"] == "report.ready"
    )
    assert [int(event["id"]) for event in events] == list(range(1, len(events) + 1))


def test_a_reconnecting_page_gets_only_what_it_missed(setup):
    client, _, _ = setup
    investigation = client.post("/webhooks/alertmanager", json=webhook(alert())).json()[
        "started"
    ]
    response = client.get(
        f"/investigations/{investigation}/events", headers={"Last-Event-ID": "4"}
    )
    assert int(parse(response.text)[0]["id"]) == 5


def test_feedback_and_unknown_investigations(setup):
    client, runner, _ = setup
    investigation = client.post("/webhooks/alertmanager", json=webhook(alert())).json()[
        "started"
    ]
    assert (
        client.post(
            f"/investigations/{investigation}/feedback", json={"correct": True}
        ).status_code
        == 204
    )
    with runner.store._connect() as db:
        assert db.execute("SELECT correct FROM feedback").fetchone()[0] == 1
    for path in ["/investigations/nope", "/investigations/nope/events"]:
        assert client.get(path).status_code == 404
