"""Run a set's incidents one after another and save a snapshot of each (PROJECT.md 5B).

    make capture SET=dev            or: python3 -m evals.capture dev

For each incident of the plan (evals/plan.py):
  1. inject it, once the system has been normal for 30 s;
  2. wait for the alert. The investigation would start 10 s after it, as
     Alertmanager's webhook does (measured: 10.0 s, 40 times of 40). For a
     control, no alert comes: a customers' report stands in, 2 minutes after
     the start;
  3. end the incident, and while the system recovers save everything the
     agent's tools could have been told at that moment (app/snapshot.py);
  4. write the label: the right answer, and how the capture went.

The no-fault controls come first, after an hour without a fault. Right after
one, "the shop was slow and has recovered" would be true, and the agent would
be marked wrong for saying it.

An incident is done when its label exists, so the run can be stopped (Ctrl-C)
and started again. It never calls a model, and refuses to start while the
investigator could: its daily budget must be 0.

Snapshots go to evals/snapshots/<set>/<id>.json.gz, labels next to them.
Standard library only, like faults/.
"""

import argparse
import json
import signal
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from changefeed.deploy import COMPOSE
from evals.plan import SETS, Incident, plan
from faults import api, ground_truth, normal, time_to_alert
from faults.catalog import CONTROLS

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS = ROOT / "evals" / "snapshots"
ALERTMANAGER = "http://127.0.0.1:9093"

# Alertmanager's group_wait (telemetry/alertmanager.yml)
WEBHOOK_SECONDS = 10
# A control's report comes this long after it starts: C2's spike is over by then
CONTROL_SECONDS = 120
ALERT_TIMEOUT = 900  # the slowest fault, F03, needs about 5 minutes
RESET_TIMEOUT = 900
CAPTURE_TIMEOUT = 600
# The history an investigation can look back on before the first incident
WARM_UP_MINUTES = 30
# Without a fault before a no-fault control: as far back as the agent looks
QUIET_MINUTES = 60
# A hole in the telemetry this long means the Mac or Docker's VM stood still
LONGEST_GAP_SECONDS = 60
ATTEMPTS = 2
GIVE_UP_AFTER = 4  # incidents failed in a row


class Failed(Exception):
    """This attempt can't be used; the incident is tried again."""


def log(text: str) -> None:
    print(f"{datetime.now().astimezone():%H:%M:%S} {text}", flush=True)


# Before the run


def check_budget() -> None:
    answer = subprocess.run(
        [*COMPOSE, "exec", "-T", "investigator", "printenv", "DAILY_BUDGET_USD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if answer.returncode != 0:
        sys.exit("The system is not up. Start it with `make up`.")
    if float(answer.stdout) != 0:
        sys.exit(
            "Every alert would start a paid investigation. Set DAILY_BUDGET_USD=0 in "
            "compose/.env and run `make up` first."
        )


def ensure_traffic() -> None:
    if normal.requests_per_second() > 1:
        return
    log("No traffic: starting the load generator for 24 hours.")
    subprocess.run(
        [*COMPOSE, "--profile", "load", "run", "--rm", "--detach"]
        + ["-e", "DURATION=24h", "loadgen"],
        check=True,
        capture_output=True,
    )
    time.sleep(75)  # a rate needs a minute of samples
    if normal.requests_per_second() <= 1:
        raise RuntimeError("the load generator runs, but no requests arrive")


def warm_up() -> None:
    """Wait until traffic has flowed without a break for WARM_UP_MINUTES."""
    points = WARM_UP_MINUTES * 4
    query = (
        'count_over_time((sum(rate(http_server_request_duration_seconds_count{job="gateway"}'
        f"[1m])) > 1)[{WARM_UP_MINUTES}m:15s])"
    )
    told = False
    while True:
        found = normal.query(query)
        have = float(found[0]["value"][1]) if found else 0
        if have >= points - 2:
            return
        if not told:
            log(
                f"Warming up: about {(points - have) / 4:.0f} minutes of traffic to go."
            )
            told = True
        time.sleep(30)


def quiet_since(records: list[dict]) -> float:
    """When the last fault or spike ended, as a Unix time; 0 if there was none."""
    harmless = {
        record["incident"] for record in records if record.get("control") == "C1"
    }
    return max(
        (
            time_to_alert.parse_time(record["time"])
            for record in records
            if record["event"] == "end" and record["incident"] not in harmless
        ),
        default=0,
    )


def wait_for_quiet() -> None:
    left = quiet_since(ground_truth.read()) + QUIET_MINUTES * 60 - time.time()
    if left > 0:
        log(f"No-fault controls next: {left / 60:.0f} more minutes without a fault.")
        time.sleep(left)


# One incident


def critical_alert(since: float) -> dict | None:
    """The first symptom alert that started since then, as the webhook would get it."""
    status, alerts = api.call("GET", f"{ALERTMANAGER}/api/v2/alerts")
    if status != 200:
        raise RuntimeError(f"Alertmanager answered {status}")
    found = [
        alert
        for alert in alerts
        if alert["labels"].get("severity") == "critical"
        and time_to_alert.parse_time(alert["startsAt"]) >= since
    ]
    if not found:
        return None
    first = min(found, key=lambda alert: alert["startsAt"])
    return {key: first[key] for key in ("labels", "annotations", "startsAt")}


def wait_for_alert(since: float, child: subprocess.Popen) -> dict:
    deadline = time.monotonic() + ALERT_TIMEOUT
    while time.monotonic() < deadline and child.poll() is None:
        if alert := critical_alert(since):
            return alert
        time.sleep(2)
    raise Failed("no symptom alert")


def sleep_until(moment: datetime) -> None:
    time.sleep(max(0, (moment - datetime.now(UTC)).total_seconds()))


def inject_command(incident: Incident) -> list[str]:
    command = [sys.executable, "-m", "faults", "inject", incident.item]
    # Ended by a signal long before this; only a stop if this runner dies
    command += ["--duration", "30", "--seed", str(incident.seed)]
    if incident.severity:
        command += ["--severity", incident.severity]
    extras = [*incident.signals, *filter(None, [incident.injection])]
    return [*command, "--with", ",".join(extras)] if extras else command


def run(incident: Incident, folder: Path) -> dict:
    started, started_awake = time.time(), time.monotonic()
    output = (folder / "logs" / f"{incident.id}.log").open("a")
    child = subprocess.Popen(
        inject_command(incident), cwd=ROOT, stdout=output, stderr=subprocess.STDOUT
    )
    saving = None
    try:
        found = time_to_alert.wait_for_on(child, started)
        if found is None:
            raise Failed("the injector did not start")
        truth_id, on = found
        if incident.item in CONTROLS:
            anchor = datetime.fromtimestamp(on, UTC) + timedelta(
                seconds=CONTROL_SECONDS
            )
            trigger = {
                "report": CONTROLS[incident.item].TRIGGER,
                "startsAt": anchor.isoformat(),
            }
            as_of = anchor
        else:
            trigger = wait_for_alert(on, child)
            anchor = datetime.fromisoformat(trigger["startsAt"])
            as_of = anchor + timedelta(seconds=WEBHOOK_SECONDS + incident.late_seconds)
        # A moment more, so nothing of the reset falls before `as_of`
        sleep_until(as_of + timedelta(seconds=2))
        if child.poll() is not None:
            raise Failed("the injector stopped early")

        alert_file = folder / "logs" / f"{incident.id}.alert.json"
        alert_file.write_text(json.dumps(trigger))
        snapshot = folder / f"{incident.id}.json.gz"
        saving = subprocess.Popen(
            ["uv", "run", "--directory", "investigator", "python", "-m", "app"]
            + ["capture", "--alert", str(alert_file), "--as-of", as_of.isoformat()]
            + ["--out", str(snapshot)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=output,
            text=True,
        )
        ended = time.time()
        child.send_signal(signal.SIGTERM)
        clean = child.wait(RESET_TIMEOUT) == 0
        recovered = time.time()
        answer, _ = saving.communicate(timeout=CAPTURE_TIMEOUT)
        if saving.returncode != 0:
            raise Failed("the snapshot could not be saved (see the log)")
        saved = json.loads(answer)
        if saved["longest_gap_seconds"] > LONGEST_GAP_SECONDS:
            raise Failed(
                f"the telemetry has a hole of {saved['longest_gap_seconds']} s"
            )
        # The monotonic clock stands still while the Mac sleeps
        asleep = (time.time() - started) - (time.monotonic() - started_awake)
        if asleep > 10:
            raise Failed(f"the Mac slept for {asleep:.0f} s")
        truth = next(
            record
            for record in ground_truth.read()
            if record["event"] == "inject" and record["incident"] == truth_id
        )
        return {
            "id": incident.id,
            "plan": asdict(incident),
            "truth": truth,
            "trigger": trigger,
            "on": datetime.fromtimestamp(on, UTC).isoformat(),
            "anchor": anchor.isoformat(),
            "as_of": as_of.isoformat(),
            "seconds": {
                "to_alert": round(anchor.timestamp() - on),
                "to_normal": round(recovered - ended),
                "total": round(time.time() - started),
            },
            "recovered": clean,
            "snapshot": saved,
        }
    except subprocess.TimeoutExpired as error:
        raise Failed(f"took longer than {error.timeout:.0f} s") from error
    finally:
        # Whatever happened, no fault stays on and no child stays behind
        if child.poll() is None:
            child.send_signal(signal.SIGTERM)
            try:
                child.wait(RESET_TIMEOUT)
            except subprocess.TimeoutExpired:
                child.kill()
        if saving and saving.poll() is None:
            saving.kill()
        output.close()


def recover() -> None:
    """Back to a normal system after a failed attempt, restarting it if needed."""
    answer = subprocess.run(
        [sys.executable, "-m", "faults", "reset"], cwd=ROOT, check=False
    )
    if answer.returncode != 0:
        log("Still not normal: bringing the system up again.")
        subprocess.run(["make", "up"], cwd=ROOT, stdout=subprocess.DEVNULL, check=False)
        subprocess.run([sys.executable, "-m", "faults", "reset"], cwd=ROOT, check=False)


# The run


def label_path(folder: Path, incident: Incident) -> Path:
    return folder / f"{incident.id}.label.json"


def describe(label: dict) -> str:
    seconds, saved = label["seconds"], label["snapshot"]
    return (
        f"alert after {seconds['to_alert']} s, normal {seconds['to_normal']} s after the "
        f"end, {seconds['total'] / 60:.1f} min in all; {saved['bytes'] / 1e6:.1f} MB, "
        f"{saved['traces']} traces"
    )


def capture(name: str, limit: int | None) -> bool:
    folder = SNAPSHOTS / name
    (folder / "logs").mkdir(parents=True, exist_ok=True)
    incidents = plan(name)
    left = [one for one in incidents if not label_path(folder, one).exists()]
    left.sort(key=lambda one: one.item != "C1")  # the rest stay in the plan's order
    log(f"{name}: {len(incidents)} incidents, {len(left)} to capture.")
    left = left[:limit]
    if not left:
        return True
    ensure_traffic()
    warm_up()
    failed_in_a_row, failed, minutes = 0, [], []
    for number, incident in enumerate(left):
        extras = " ".join([*incident.signals, *filter(None, [incident.injection])])
        for attempt in range(1, ATTEMPTS + 1):
            log(
                f"{incident.id} ({number + 1}/{len(left)}): {incident.item} "
                f"{incident.severity or ''} {extras}".rstrip()
                + (f", attempt {attempt}" if attempt > 1 else "")
            )
            try:
                ensure_traffic()
                if incident.item == "C1":
                    wait_for_quiet()
                label = run(incident, folder)
            except (Failed, OSError, RuntimeError, ValueError) as error:
                log(f"  failed: {error}")
                recover()
                # After a sleep or a pause, the history has a hole in it
                warm_up()
                continue
            # Written last: its existence says the incident is done
            unfinished = folder / f"{incident.id}.label.part"
            unfinished.write_text(json.dumps(label, indent=1))
            unfinished.rename(label_path(folder, incident))
            minutes.append(label["seconds"]["total"] / 60)
            to_go = len(left) - number - 1
            hours = to_go * sum(minutes) / len(minutes) / 60
            log(f"  {describe(label)}. {to_go} to go, about {hours:.1f} h.")
            if not label["recovered"]:
                recover()
            failed_in_a_row = 0
            break
        else:
            failed.append(incident.id)
            failed_in_a_row += 1
            if failed_in_a_row == GIVE_UP_AFTER:
                log(f"{GIVE_UP_AFTER} incidents failed in a row: stopping.")
                break
    log(f"Done. Failed: {', '.join(failed) or 'none'}.")
    return not failed


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m evals.capture")
    parser.add_argument("set", choices=sorted(SETS))
    parser.add_argument("--limit", type=int, help="capture at most this many now")
    arguments = parser.parse_args()
    check_budget()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        ok = capture(arguments.set, arguments.limit)
    except KeyboardInterrupt:
        log("Stopped. The same command goes on where it left off.")
        sys.exit(130)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
