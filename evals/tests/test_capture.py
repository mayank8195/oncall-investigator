"""The capture runner's decisions; the runs themselves need the live system."""

import json

from evals import capture
from evals.plan import plan


def alert(name, severity, starts_at):
    return {
        "labels": {"alertname": name, "severity": severity},
        "annotations": {"summary": name},
        "startsAt": starts_at,
        "fingerprint": "x",
    }


def test_the_first_symptom_alert_of_this_incident_starts_it(monkeypatch):
    alerts = [
        alert("HighLatency", "critical", "2027-01-01T10:00:00Z"),  # the last incident's
        alert("ContainerRestarted", "warning", "2027-01-01T10:10:05Z"),  # not a symptom
        alert("HighErrorRatio", "critical", "2027-01-01T10:12:00Z"),
        alert("HighLatency", "critical", "2027-01-01T10:11:00Z"),
    ]
    monkeypatch.setattr(capture.api, "call", lambda *_: (200, alerts))
    since = capture.time_to_alert.parse_time("2027-01-01T10:10:00Z")
    found = capture.critical_alert(since)
    # Only what Alertmanager's webhook would pass on
    assert found == {
        "labels": {"alertname": "HighLatency", "severity": "critical"},
        "annotations": {"summary": "HighLatency"},
        "startsAt": "2027-01-01T10:11:00Z",
    }


def test_the_injector_gets_the_whole_plan():
    incident = next(one for one in plan("dev") if one.injection and one.signals)
    command = capture.inject_command(incident)
    assert command[3:5] == ["inject", incident.item]
    assert command[command.index("--seed") + 1] == str(incident.seed)
    assert command[command.index("--with") + 1].split(",") == [
        *incident.signals,
        incident.injection,
    ]


def test_an_incident_is_done_when_its_label_exists(monkeypatch, tmp_path):
    """Two incidents, one failing at first: each label is written once, and a
    second run has nothing left to do."""
    monkeypatch.setattr(capture, "SNAPSHOTS", tmp_path)
    for name in ("ensure_traffic", "warm_up", "recover"):
        monkeypatch.setattr(capture, name, lambda: None)
    ran = []

    def run(incident, folder):
        ran.append(incident.id)
        if len(ran) == 1:
            raise capture.Failed("no symptom alert")
        return {
            "id": incident.id,
            "recovered": True,
            "seconds": {"to_alert": 100, "to_normal": 80, "total": 300},
            "snapshot": {"bytes": 10**6, "traces": 2000},
        }

    monkeypatch.setattr(capture, "run", run)
    monkeypatch.setattr(capture, "plan", lambda name: plan(name)[:2])
    assert capture.capture("dev", None)
    assert ran == ["dev-001", "dev-001", "dev-002"]
    label = json.loads((tmp_path / "dev" / "dev-002.label.json").read_text())
    assert label["id"] == "dev-002"
    assert capture.capture("dev", None) and len(ran) == 3


def test_quiet_counts_from_the_last_fault_or_spike_not_from_a_no_fault_control():
    records = [
        {
            "time": "2027-01-01T10:00:00Z",
            "event": "inject",
            "incident": "a",
            "fault": "F01",
        },
        {"time": "2027-01-01T10:10:00Z", "event": "end", "incident": "a"},
        {
            "time": "2027-01-01T10:20:00Z",
            "event": "inject",
            "incident": "b",
            "control": "C2",
        },
        {"time": "2027-01-01T10:24:00Z", "event": "end", "incident": "b"},
        {
            "time": "2027-01-01T11:30:00Z",
            "event": "inject",
            "incident": "c",
            "control": "C1",
        },
        {"time": "2027-01-01T11:35:00Z", "event": "end", "incident": "c"},
    ]
    expected = capture.time_to_alert.parse_time("2027-01-01T10:24:00Z")
    assert capture.quiet_since(records) == expected
    assert capture.quiet_since([]) == 0


def test_the_no_fault_controls_are_captured_first(monkeypatch, tmp_path):
    monkeypatch.setattr(capture, "SNAPSHOTS", tmp_path)
    for name in ("ensure_traffic", "warm_up", "recover"):
        monkeypatch.setattr(capture, name, lambda: None)
    steps = []
    monkeypatch.setattr(capture, "wait_for_quiet", lambda: steps.append("quiet"))

    def run(incident, folder):
        steps.append(incident.item)
        return {
            "id": incident.id,
            "recovered": True,
            "seconds": {"to_alert": 100, "to_normal": 80, "total": 300},
            "snapshot": {"bytes": 10**6, "traces": 2000},
        }

    monkeypatch.setattr(capture, "run", run)
    assert capture.capture("dev", None)
    assert steps[:10] == ["quiet", "C1"] * 5
    assert "C1" not in steps[10:] and len(steps) == 65
