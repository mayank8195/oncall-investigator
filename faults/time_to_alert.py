"""Measure how long each fault takes to page: inject it, watch the alerts, stop it.

  python3 -m faults.time_to_alert F01 F02 --severity medium
  python3 -m faults.time_to_alert C1 --with R1,P3

For each ID in turn it runs `python3 -m faults inject` in a child process and
watches Prometheus's alerts every POLL_SECONDS, timed from the incident's "on"
event in the ground truth (when the fault turned on, after any lead). Symptom
alerts, the ones that start an investigation (severity critical: HighErrorRatio,
HighLatency, ServiceSilent; D50), decide the result. Others are recorded too.

A minute after the first symptom alert fires (enough to see it on the
dashboards), or after --max-wait without one, it sends the child a stop
signal: the child resets and waits for the system to be normal. That wait is
recorded as the time to recover.

Results are printed and appended to faults/data/time-to-alert.jsonl.
"""

import argparse
import json
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from faults import api, ground_truth, normal

RESULTS = Path(__file__).resolve().parent / "data" / "time-to-alert.jsonl"
POLL_SECONDS = 5


def parse_time(text: str) -> float:
    """An RFC 3339 time, as Prometheus and the ground truth write it, in Unix seconds."""
    return datetime.fromisoformat(text).timestamp()


def alert_key(labels: dict) -> str:
    where = labels.get("job") or labels.get("compose_service") or ""
    return f"{labels['alertname']}({where})"


def note_alerts(alerts: list[dict], on: float, now: float, seen: dict) -> None:
    """Record, per alert, seconds from "on" to pending and to firing, the first
    time each is seen. Prometheus gives when an alert became pending
    (activeAt); firing is when it is first seen firing, to POLL_SECONDS."""
    for alert in alerts:
        key = alert_key(alert["labels"])
        entry = seen.setdefault(
            key,
            {
                "symptom": alert["labels"].get("severity") == "critical",
                "pending": round(parse_time(alert["activeAt"]) - on),
                "firing": None,
            },
        )
        if alert["state"] == "firing" and entry["firing"] is None:
            entry["firing"] = round(now - on)


def first_symptom(seen: dict) -> tuple[str, int] | None:
    """The symptom alert that fired first, and when."""
    fired = [
        (entry["firing"], key)
        for key, entry in seen.items()
        if entry["symptom"] and entry["firing"] is not None
    ]
    if not fired:
        return None
    seconds, key = min(fired)
    return key, seconds


def active_alerts() -> list[dict]:
    status, answer = api.call("GET", f"{normal.PROMETHEUS}/api/v1/alerts")
    if status != 200:
        raise RuntimeError(f"Prometheus answered {status} to /api/v1/alerts")
    return answer["data"]["alerts"]


def wait_for_on(child: subprocess.Popen, started: float) -> tuple[str, float] | None:
    """The new incident's ID and the time its fault turned on, once recorded."""
    while child.poll() is None:
        records = ground_truth.read()
        new = [
            r
            for r in records
            if r["event"] == "inject" and parse_time(r["time"]) >= started - 1
        ]
        if new:
            incident = new[-1]["incident"]
            on = [
                r for r in records if r["event"] == "on" and r["incident"] == incident
            ]
            if on:
                return incident, parse_time(on[0]["time"])
        time.sleep(1)
    return None


def measure(
    item_id: str,
    severity: str,
    with_ids: str,
    max_wait: float,
    after_alert: float,
) -> dict:
    command = [sys.executable, "-m", "faults", "inject", item_id]
    command += ["--severity", severity, "--duration", "60"]
    if with_ids:
        command += ["--with", with_ids]
    started = time.time()
    # The child's output goes straight to this terminal
    child = subprocess.Popen(command)
    result = {"id": item_id, "severity": severity, "with": with_ids or None}
    found = wait_for_on(child, started)
    if found is None:
        child.wait()
        return {**result, "error": f"inject exited with {child.returncode}"}
    result["incident"], on = found

    seen: dict = {}
    stop_at = on + max_wait
    while time.time() < stop_at and child.poll() is None:
        note_alerts(active_alerts(), on, time.time(), seen)
        first = first_symptom(seen)
        if first:
            stop_at = min(stop_at, on + first[1] + after_alert)
        time.sleep(POLL_SECONDS)

    stopping = time.time()
    child.send_signal(signal.SIGTERM)
    child.wait()
    first = first_symptom(seen)
    return {
        **result,
        "first_alert": first[0] if first else None,
        "seconds_to_alert": first[1] if first else None,
        "alerts": seen,
        "seconds_to_normal": round(time.time() - stopping),
        "reset_ok": child.returncode == 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m faults.time_to_alert")
    parser.add_argument("ids", nargs="+", type=str.upper)
    parser.add_argument(
        "--severity", choices=("low", "medium", "high"), default="medium"
    )
    parser.add_argument("--with", dest="with_ids", default="", metavar="R1,P2,...")
    parser.add_argument(
        "--max-wait", type=float, default=480, metavar="SECONDS", help="default 480"
    )
    parser.add_argument(
        "--after-alert",
        type=float,
        default=60,
        metavar="SECONDS",
        help="how long to keep the fault on after the first symptom alert; default 60",
    )
    args = parser.parse_args()

    rows = []
    for item_id in args.ids:
        result = measure(
            item_id, args.severity, args.with_ids, args.max_wait, args.after_alert
        )
        result["time"] = ground_truth.now()
        ground_truth.append(result, RESULTS)
        rows.append(result)
        print(json.dumps(result), flush=True)

    print("\nID   severity  first symptom alert             s to alert  s to normal")
    for row in rows:
        print(
            f"{row['id']:<4} {row['severity']:<9} {row.get('first_alert')!s:<31}"
            f" {row.get('seconds_to_alert')!s:>10}  {row.get('seconds_to_normal')!s:>11}"
        )


if __name__ == "__main__":
    main()
