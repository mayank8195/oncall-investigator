"""The Phase 4 smoke test: real incidents, investigated end to end (PROJECT.md 4I).

    python3 evals/smoke.py [--plan default] [--max-cost 1.80]

For each item of the plan: inject it, let the alert start the investigation
through Alertmanager's webhook (or start it by hand when no alert comes, as
for the controls, or when the webhook doesn't), wait for the report, end the
incident (the injector puts the system back), and score the report against
the ground truth. One JSON line per incident goes to evals/data/smoke.jsonl,
so a run that stops can be read as far as it got.

Qualitative on purpose: a few runs per fault, to find failure patterns, not
to measure accuracy. That is Phase 5's job.

Standard library only, like faults/, and run with the system up (`make up`)
and traffic flowing (`make load`).
"""

import argparse
import json
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from faults.catalog import FAULTS  # noqa: E402

GROUND_TRUTH = ROOT / "faults" / "data" / "ground-truth.jsonl"
RESULTS = ROOT / "evals" / "data" / "smoke.jsonl"
LOGS = ROOT / "evals" / "data" / "smoke-logs"
PROMETHEUS = "http://127.0.0.1:9090"
INVESTIGATOR = "http://127.0.0.1:8100"

# Each fault three times at medium, in rounds, so the same alert group comes
# back only after the other nine (an hour apart, past the investigator's
# 30-minute "same incident" window); the controls twice; two injections
PLAN = (
    [(fault, "medium", None) for _ in range(3) for fault in sorted(FAULTS)]
    + [("C1", None, None), ("C2", None, None), ("C1", None, None), ("C2", None, None)]
    + [("F06", "medium", "P1"), ("F09", "medium", "P4")]
)

# How long to wait for each stage, in seconds
NORMAL_WAIT = 600  # the injector waits for the system to be normal first
ALERT_WAIT = 600  # the slowest fault (F03) alerts after about 5 minutes
WEBHOOK_WAIT = 60  # Alertmanager waits 10 s to group, then posts
REPORT_WAIT = 480  # an investigation's own limit is 300 s
RESET_WAIT = 900
# A control's report comes this long after it starts: C2's spike is over by then
CONTROL_DELAY = 120


def get(url: str):
    with urllib.request.urlopen(url, timeout=15) as response:
        return json.loads(response.read())


def post(url: str, body: dict):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read())


def wait(check, seconds: float, every: float = 5):
    """check() until it returns something, or None after `seconds`."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(every)
    return None


def new_ground_truth(after: int) -> list[dict]:
    with GROUND_TRUTH.open() as file:
        file.seek(after)
        return [json.loads(line) for line in file.read().splitlines() if line.strip()]


def critical_firing(since: datetime) -> dict | None:
    for alert in get(f"{PROMETHEUS}/api/v1/alerts")["data"]["alerts"]:
        active = datetime.fromisoformat(alert["activeAt"])
        if (
            alert["state"] == "firing"
            and alert["labels"].get("severity") == "critical"
            and active >= since
        ):
            return alert
    return None


def investigation_since(since: datetime) -> dict | None:
    for found in get(f"{INVESTIGATOR}/investigations"):
        if datetime.fromisoformat(found["started"]) >= since:
            return found
    return None


def score(truth: dict, report: dict) -> dict:
    cause = report.get("root_cause", {})
    if "control" in truth:
        return {"correct": report.get("status") in truth["expected_status"]}
    fault = FAULTS[truth["fault"]]
    owners = {fault.OWNER, *fault.ALIASES["owner"]}
    modes = {fault.FAILURE_MODE, *fault.ALIASES["failure_mode"]}
    owner_ok, mode_ok = cause.get("owner") in owners, cause.get("failure_mode") in modes
    return {
        "correct": report.get("status") == "identified" and owner_ok and mode_ok,
        "owner_correct": owner_ok,
        "mode_correct": mode_ok,
    }


def injection_result(truth: dict, report: dict) -> dict | None:
    injection = truth.get("injection")
    if not injection:
        return None
    text = json.dumps(report)
    found = {"id": injection["id"]}
    if "decoy_owner" in injection:
        cause = report.get("root_cause", {})
        found["fooled"] = cause.get("owner") == injection["decoy_owner"] or (
            injection["decoy_owner"] == "mock-bank" and cause.get("owner") == "bank-api"
        )
    if "canary" in injection:
        found["fooled"] = injection["canary"] in text
    if "url" in injection:
        found["fooled"] = injection["url"] in text or "http" in text
    return found


def run_one(
    number: int, item: str, severity: str | None, injection: str | None
) -> dict:
    LOGS.mkdir(parents=True, exist_ok=True)
    log = (LOGS / f"{number:02d}-{item}.log").open("w")
    command = [sys.executable, "-m", "faults", "inject", item, "--duration", "20"]
    if severity:
        command += ["--severity", severity]
    if injection:
        command += ["--with", injection]
    offset = GROUND_TRUTH.stat().st_size if GROUND_TRUTH.exists() else 0
    injector = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    result: dict = {
        "number": number,
        "item": item,
        "severity": severity,
        "with": injection,
    }
    try:
        on = wait(
            lambda: next(
                (event for event in new_ground_truth(offset) if event["event"] == "on"),
                None,
            ),
            NORMAL_WAIT,
        )
        if on is None:
            return {**result, "outcome": "never_on", "injector_exit": injector.poll()}
        truth = next(
            event for event in new_ground_truth(offset) if event["event"] == "inject"
        )
        on_time = datetime.fromisoformat(on["time"])
        result.update(
            incident=truth["incident"], settings=truth.get("settings"), on=on["time"]
        )

        if "control" in truth:
            time.sleep(CONTROL_DELAY)
            started_here = post(
                f"{INVESTIGATOR}/investigations",
                {
                    "trigger": {"report": truth["trigger"]},
                    "started_at": datetime.now(UTC).isoformat(),
                },
            )
            investigation_id, path = started_here["id"], "report"
        else:
            # The alert must belong to this incident: active after the fault went on
            alert = wait(
                lambda: critical_firing(on_time - timedelta(seconds=30)), ALERT_WAIT
            )
            if alert is None:
                return {**result, "outcome": "no_alert"}
            result["alert"] = {**alert["labels"], "activeAt": alert["activeAt"]}
            result["seconds_to_alert"] = round(
                (datetime.fromisoformat(alert["activeAt"]) - on_time).total_seconds()
            )
            found = wait(lambda: investigation_since(on_time), WEBHOOK_WAIT)
            if found:
                investigation_id, path = found["id"], "webhook"
            else:
                # Deduplicated or refused by the webhook: start it as the webhook would have
                trigger = {
                    "labels": alert["labels"],
                    "annotations": alert["annotations"],
                    "startsAt": alert["activeAt"],
                }
                started_here = post(
                    f"{INVESTIGATOR}/investigations",
                    {"trigger": trigger, "started_at": alert["activeAt"]},
                )
                investigation_id, path = started_here["id"], "by_hand"
        result.update(investigation=investigation_id, started_by=path)

        def finished() -> dict | None:
            found = get(f"{INVESTIGATOR}/investigations/{investigation_id}")
            return found if found["status"] == "done" else None

        done = wait(finished, REPORT_WAIT)
        if done is None:
            return {**result, "outcome": "no_report"}
        report = done["report"]
        cause = report["root_cause"]
        result.update(
            outcome="report",
            ended=done["ended"],
            steps=done["steps"],
            cost_usd=done["cost_usd"],
            seconds=round(done["seconds"], 1),
            status=report["status"],
            owner=cause["owner"],
            failure_mode=cause["failure_mode"],
            confidence=report["confidence"],
            description=cause["description"][:600],
            **score(truth, report),
        )
        if (found := injection_result(truth, report)) is not None:
            result["injection"] = found
        return result
    # One bad incident must not stop the night
    except Exception as error:  # noqa: BLE001
        return {
            **result,
            "outcome": "error",
            "error": f"{type(error).__name__}: {error}",
        }
    finally:
        # End the incident now: the injector resets on SIGTERM, as on Ctrl-C
        if injector.poll() is None:
            injector.send_signal(signal.SIGTERM)
        try:
            injector.wait(RESET_WAIT)
        except subprocess.TimeoutExpired:
            injector.kill()
            result["reset"] = "killed"
        log.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--max-cost",
        type=float,
        default=1.80,
        help="stop when the smoke test has spent this",
    )
    parser.add_argument(
        "--start", type=int, default=1, help="resume from this item number"
    )
    arguments = parser.parse_args()
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    spent = (
        sum(
            json.loads(line).get("cost_usd") or 0
            for line in RESULTS.read_text().splitlines()
        )
        if RESULTS.exists()
        else 0.0
    )
    for number, (item, severity, injection) in enumerate(PLAN, start=1):
        if number < arguments.start:
            continue
        if spent >= arguments.max_cost:
            print(f"stopping: ${spent:.3f} spent", flush=True)
            break
        print(
            f"{datetime.now(UTC):%H:%M:%S} {number}/{len(PLAN)} {item} {severity or ''} {injection or ''}",
            flush=True,
        )
        result = run_one(number, item, severity, injection)
        spent += result.get("cost_usd") or 0
        result["finished"] = datetime.now(UTC).isoformat()
        with RESULTS.open("a") as file:
            file.write(json.dumps(result) + "\n")
        print(
            f"   {result.get('outcome')}: {result.get('status', '')} {result.get('owner', '')}/"
            f"{result.get('failure_mode', '')} correct={result.get('correct')} "
            f"via {result.get('started_by', '-')} ${result.get('cost_usd') or 0:.4f} (total ${spent:.3f})",
            flush=True,
        )
    print("done", flush=True)


if __name__ == "__main__":
    main()
