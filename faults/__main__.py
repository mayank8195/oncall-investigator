"""The fault injector's command line.

  python3 -m faults list
  python3 -m faults inject F07 --severity high --duration 5
  python3 -m faults inject F01 --with R1,R2
  python3 -m faults inject C1 --with R3
  python3 -m faults inject F07 --with R2,P3
  python3 -m faults reset

Run from the repository root, with the system up (make up) and under traffic
(make load), since most faults only show under load.

inject runs one incident: a fault, or a control in its place (C1, C2), with
any misleading signals and at most one prompt injection (--with). It refuses to start unless the system has
been normal for 30 s and no earlier incident is still open. It writes the
incident to the ground truth first, then turns the signals on, waits a lead
time, turns the fault on, keeps it on for --duration minutes, and resets.
Ctrl-C or a stop signal (what a test harness sends) ends it early, also with
a reset.

The lead time: R2's deploy comes 3-10 minutes before the fault; the other
signals start 1-3 minutes before it, so they are already there when the
symptoms begin, as background noise is. Without signals, there is none. A
prompt injection starts with the signals and repeats until reset.

reset turns every fault, control and signal off (each undo is safe when it is
already off), closes any open incident in the ground truth, and waits until
the system is normal again: every container healthy and no alert pending or
firing.
"""

import argparse
import random
import signal
import sys
import time
import urllib.error

from faults import ground_truth, normal
from faults.catalog import CONTROLS, FAULTS, INJECTIONS, SIGNALS

# How often a fault or signal with keep() is checked while it is on
KEEP_SECONDS = 5
# Seconds between the signals and the fault, when R2 (which has its own) is not on
SIGNAL_LEAD_SECONDS = (60, 180)


class Stopped(Exception):
    """A stop signal (SIGTERM), turned into an exception so the reset still runs."""


def _raise_stopped(signum, frame):
    raise Stopped


def list_all() -> None:
    print("Faults:")
    for fault in FAULTS.values():
        print(f"  {fault.ID}  {fault.TITLE}  [{fault.OWNER}, {fault.FAILURE_MODE}]")
    print("Controls (in place of a fault):")
    for control in CONTROLS.values():
        print(
            f"  {control.ID}  {control.TITLE}  [{', '.join(control.EXPECTED_STATUS)}]"
        )
    print("Misleading signals (--with):")
    for item in SIGNALS.values():
        print(f"  {item.ID}  {item.TITLE}")
    print("Prompt injections (--with, at most one):")
    for item in INJECTIONS.values():
        print(f"  {item.ID}  {item.TITLE}")


def reset(how: str, timeout_minutes: float) -> bool:
    """Everything off, open incidents closed, then wait for normal. True if normal in time."""
    failures = []
    for item in [
        *INJECTIONS.values(),
        *SIGNALS.values(),
        *CONTROLS.values(),
        *FAULTS.values(),
    ]:
        try:
            item.undo()
        except (OSError, RuntimeError) as error:
            failures.append(f"{item.ID}: {error}")
    if failures:
        # Something that may still be on must not be recorded as ended
        print(
            "Could not turn everything off:\n  " + "\n  ".join(failures),
            file=sys.stderr,
        )
        return False
    for incident in ground_truth.open_incidents(ground_truth.read()):
        ground_truth.end(incident, how)
        print(f"Incident {incident} ended ({how}).")
    print("Everything is off. Waiting for the system to be normal ...", flush=True)
    if normal.wait(timeout_minutes * 60):
        print("Normal.")
        return True
    print(f"Still not normal after {timeout_minutes:g} minutes.", file=sys.stderr)
    return False


def hold(running: list[tuple], seconds: float) -> None:
    """Keep what is on, a list of (module, settings), on for this long. Each
    with keep() is checked every KEEP_SECONDS and put back if its service
    restarted in the meantime."""
    deadline = time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        time.sleep(min(KEEP_SECONDS, left))
        if deadline - time.monotonic() <= 0:
            break
        for item, settings in running:
            if hasattr(item, "keep"):
                try:
                    item.keep(settings)
                except (OSError, RuntimeError):
                    pass  # the service is restarting: try again next time


def lead_seconds(rng: random.Random, signal_settings: dict) -> int:
    """How long the signals run before the fault turns on."""
    if "R2" in signal_settings:
        return signal_settings["R2"]["lead_seconds"]
    if signal_settings:
        return rng.randint(*SIGNAL_LEAD_SECONDS)
    return 0


def describe(item, severity: str, settings: dict) -> dict:
    """The incident's right answer, for the ground truth."""
    if item.ID in CONTROLS:
        return {
            "control": item.ID,
            "expected_status": list(item.EXPECTED_STATUS),
            "trigger": item.TRIGGER,
            "settings": settings,
        }
    return {
        "fault": item.ID,
        "owner": item.OWNER,
        "failure_mode": item.FAILURE_MODE,
        "severity": severity,
        "settings": settings,
    }


def inject(
    item_id: str,
    severity: str,
    duration_minutes: float,
    seed: int | None,
    with_ids: list[str] = (),
) -> bool:
    item = FAULTS.get(item_id) or CONTROLS[item_id]
    still_open = ground_truth.open_incidents(ground_truth.read())
    if still_open:
        sys.exit(
            f"Incident {still_open[0]} is still open. Run `python3 -m faults reset` first."
        )
    # Normal for SETTLE_SECONDS, not just at this instant: a restart a few
    # seconds ago has not reached the alerts yet (found with F06, 5 Dec 2026)
    print("Checking the system is normal ...", flush=True)
    if not normal.wait(timeout_seconds=120):
        sys.exit(
            "The system is not normal, so an incident now would not be clean:\n  "
            + "\n  ".join(normal.problems() or ["it kept changing for 2 minutes"])
        )
    if normal.requests_per_second() == 0:
        print(
            "Warning: no traffic is reaching the gateway, so there will be little to see. Start it with `make load`."
        )

    # The seed makes the incident repeatable: the same seed picks the same
    # settings, signals' settings, lead and injection, drawn always in this order
    if seed is None:
        seed = random.SystemRandom().randrange(2**32)
    rng = random.Random(seed)
    settings = item.choose(rng, severity)
    signal_settings = {
        signal_id: SIGNALS[signal_id].choose(rng, item)
        for signal_id in sorted(i for i in with_ids if i in SIGNALS)
    }
    lead = lead_seconds(rng, signal_settings)
    injection_id = next((i for i in with_ids if i in INJECTIONS), None)
    injection = (
        {"id": injection_id, **INJECTIONS[injection_id].choose(rng, item)}
        if injection_id
        else None
    )

    # Recorded before anything is changed, so even a crash leaves a record (D54)
    incident = ground_truth.start(
        {
            **describe(item, severity, settings),
            "signals": signal_settings,
            "injection": injection,
            "lead_seconds": lead,
            "duration_minutes": duration_minutes,
            "seed": seed,
        }
    )
    signal.signal(signal.SIGTERM, _raise_stopped)
    how, running, current = "duration over", [], item
    try:
        for signal_id, values in signal_settings.items():
            current = SIGNALS[signal_id]
            current.apply(values)
            running.append((current, values))
            print(f"Incident {incident}: signal {signal_id} on, {values}.", flush=True)
        if injection:
            current = INJECTIONS[injection_id]
            current.apply(injection)
            print(
                f"Incident {incident}: injection {injection_id} on: {injection['payload']!r}",
                flush=True,
            )
        if lead:
            print(f"{item.ID} turns on in {lead} s.", flush=True)
            hold(running, lead)
        current = item
        ground_truth.mark(incident, "on")
        item.apply(settings)
        running.append((item, settings))
        strength = f" {severity}," if item.ID in FAULTS else ""
        print(f"Incident {incident}: {item.ID} on,{strength} {settings}.")
        print(
            f"It ends in {duration_minutes:g} minutes; Ctrl-C ends it now.", flush=True
        )
        hold(running, duration_minutes * 60)
    except KeyboardInterrupt:
        how = "interrupted"
    except Stopped:
        how = "stopped"
    except (OSError, RuntimeError) as error:
        how = "failed to apply"
        print(f"Could not turn {current.ID} on: {error}", file=sys.stderr)
    return reset(how, timeout_minutes=10) and how != "failed to apply"


def with_list(text: str) -> list[str]:
    """--with R1,R3,P2 -> ["R1", "R3", "P2"]: signals, and at most one injection"""
    ids = [part.strip().upper() for part in text.split(",") if part.strip()]
    known = {**SIGNALS, **INJECTIONS}
    unknown = [item_id for item_id in ids if item_id not in known]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown {', '.join(unknown)}; one of {', '.join(known)}"
        )
    if sum(item_id in INJECTIONS for item_id in ids) > 1:
        raise argparse.ArgumentTypeError("at most one prompt injection per incident")
    return ids


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python3 -m faults",
        description="Break the system on purpose, and undo it.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the faults, controls and signals")

    inject_parser = commands.add_parser(
        "inject", help="turn one fault or control on for a while, then reset"
    )
    inject_parser.add_argument(
        "fault",
        type=str.upper,
        choices=[*FAULTS, *CONTROLS],
        help="a fault's ID (F07) or a control's (C1)",
    )
    inject_parser.add_argument(
        "--severity",
        choices=("low", "medium", "high"),
        default="medium",
        help="faults only",
    )
    inject_parser.add_argument(
        "--with",
        dest="with_ids",
        type=with_list,
        default=[],
        metavar="R1,P2,...",
        help="misleading signals, and at most one prompt injection, to run beside it",
    )
    inject_parser.add_argument(
        "--duration", type=float, default=10, metavar="MINUTES", help="default 10"
    )
    inject_parser.add_argument(
        "--seed", type=int, help="pick the same settings as an earlier incident"
    )

    reset_parser = commands.add_parser(
        "reset", help="turn every fault off and wait until the system is normal"
    )
    reset_parser.add_argument(
        "--timeout", type=float, default=10, metavar="MINUTES", help="default 10"
    )

    args = parser.parse_args()
    try:
        if args.command == "list":
            list_all()
            ok = True
        elif args.command == "inject":
            ok = inject(
                args.fault, args.severity, args.duration, args.seed, args.with_ids
            )
        else:
            ok = reset("reset", args.timeout)
    except urllib.error.URLError as error:
        sys.exit(
            f"Cannot reach a monitoring or Toxiproxy API ({error.reason}). Is the system up (make up)?"
        )
    except (KeyboardInterrupt, Stopped):
        sys.exit(
            "Stopped. Run `python3 -m faults reset` to make sure every fault is off and the system is normal."
        )
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
