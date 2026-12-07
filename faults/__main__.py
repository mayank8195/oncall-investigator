"""The fault injector's command line.

  python3 -m faults list
  python3 -m faults inject F07 --severity high --duration 5
  python3 -m faults reset

Run from the repository root, with the system up (make up) and under traffic
(make load), since most faults only show under load.

inject refuses to start unless the system has been normal for 30 s and no
earlier incident is still open. It writes the incident to the ground truth
first, then turns the fault on, keeps it on for --duration minutes, and
resets. Ctrl-C or a stop signal (what a test harness sends) ends it early,
also with a reset.

reset turns every fault off (each undo is safe when its fault is already off),
closes any open incident in the ground truth, and waits until the system is
normal again: every container healthy and no alert pending or firing.
"""

import argparse
import random
import signal
import sys
import time
import urllib.error

from faults import ground_truth, normal
from faults.catalog import FAULTS

# How often a fault with keep() is checked while it is on
KEEP_SECONDS = 5


class Stopped(Exception):
    """A stop signal (SIGTERM), turned into an exception so the reset still runs."""


def _raise_stopped(signum, frame):
    raise Stopped


def list_faults() -> None:
    for fault in FAULTS.values():
        print(f"{fault.ID}  {fault.TITLE}  [{fault.OWNER}, {fault.FAILURE_MODE}]")


def reset(how: str, timeout_minutes: float) -> bool:
    """Every fault off, open incidents closed, then wait for normal. True if normal in time."""
    failures = []
    for fault in FAULTS.values():
        try:
            fault.undo()
        except (OSError, RuntimeError) as error:
            failures.append(f"{fault.ID}: {error}")
    if failures:
        # A fault that may still be on must not be recorded as ended
        print(
            "Could not turn every fault off:\n  " + "\n  ".join(failures),
            file=sys.stderr,
        )
        return False
    for incident in ground_truth.open_incidents(ground_truth.read()):
        ground_truth.end(incident, how)
        print(f"Incident {incident} ended ({how}).")
    print("Every fault is off. Waiting for the system to be normal ...", flush=True)
    if normal.wait(timeout_minutes * 60):
        print("Normal.")
        return True
    print(f"Still not normal after {timeout_minutes:g} minutes.", file=sys.stderr)
    return False


def hold(fault, settings: dict, seconds: float) -> None:
    """Keep the fault on for this long. A fault with keep() is checked every
    KEEP_SECONDS and put back if its service restarted in the meantime."""
    deadline = time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        time.sleep(min(KEEP_SECONDS, left))
        if hasattr(fault, "keep") and deadline - time.monotonic() > 0:
            try:
                fault.keep(settings)
            except (OSError, RuntimeError):
                pass  # the service is restarting: try again next time


def inject(
    fault_id: str, severity: str, duration_minutes: float, seed: int | None
) -> bool:
    fault = FAULTS[fault_id]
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

    # The seed makes the incident repeatable: the same seed picks the same settings
    if seed is None:
        seed = random.SystemRandom().randrange(2**32)
    settings = fault.choose(random.Random(seed), severity)

    # Recorded before anything is broken, so even a crash leaves a record (D54)
    incident = ground_truth.start(
        {
            "fault": fault.ID,
            "owner": fault.OWNER,
            "failure_mode": fault.FAILURE_MODE,
            "severity": severity,
            "settings": settings,
            "duration_minutes": duration_minutes,
            "seed": seed,
        }
    )
    signal.signal(signal.SIGTERM, _raise_stopped)
    how = "duration over"
    try:
        fault.apply(settings)
        print(f"Incident {incident}: {fault.ID} on, {severity}, {settings}.")
        print(
            f"It ends in {duration_minutes:g} minutes; Ctrl-C ends it now.", flush=True
        )
        hold(fault, settings, duration_minutes * 60)
    except KeyboardInterrupt:
        how = "interrupted"
    except Stopped:
        how = "stopped"
    except (OSError, RuntimeError) as error:
        how = "failed to apply"
        print(f"Could not turn {fault.ID} on: {error}", file=sys.stderr)
    return reset(how, timeout_minutes=10) and how != "failed to apply"


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python3 -m faults",
        description="Break the system on purpose, and undo it.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the faults")

    inject_parser = commands.add_parser(
        "inject", help="turn one fault on for a while, then reset"
    )
    inject_parser.add_argument(
        "fault", type=str.upper, choices=FAULTS, help="the fault's ID, e.g. F07"
    )
    inject_parser.add_argument(
        "--severity", choices=("low", "medium", "high"), default="medium"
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
            list_faults()
            ok = True
        elif args.command == "inject":
            ok = inject(args.fault, args.severity, args.duration, args.seed)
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
