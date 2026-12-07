"""F02: payments leaks database connections until its pool is empty.

Payments has a quicker check for an earlier charge, in plain JDBC
(QuickChargeCheck, used on a share of charges set by the runtime setting
quick_charge_check_percent; 0, off, by default). It closes its connection only
when a charge is found; on the usual path, a new order, it returns early and
the connection never goes back to the pool. This fault rolls the check out to
a share of charges.

Each charge that uses the check takes one of the pool's 10 connections for
good. When all 10 are taken, every request waits 3 s for a connection
(spring.datasource.hikari.connection-timeout) and fails: payments answers 500
with "Connection is not available, request timed out after 3000ms" in its
logs, orders turns that into 502, and the gateway passes it on. Payments'
readiness check also needs a connection, so Docker marks it unhealthy. At the
steady load, a little over one charge a second, the share sets how soon the
pool runs out:
  low     7-9%:   about 1.5-2 minutes (measured at 8%: all 10 taken at 105 s,
                  HighErrorRatio at 180 s)
  medium  10-14%: about 1.5 minutes (at 13%: 88 s, HighErrorRatio at 163 s)
  high    20-30%: under a minute
Once the pool is empty, every severity looks the same: no payment succeeds.

The connections stay taken after the check is turned off, so undo restarts
payments, as an engineer would; keep() turns the check back on if payments
restarted while the fault is on.
"""

import random

from faults import internal

ID = "F02"
TITLE = "Connection pool exhaustion: payments never gives some connections back"
OWNER = "payments"
FAILURE_MODE = "pool_exhaustion"
ALIASES = {
    "owner": ["payments-service"],
    "failure_mode": [
        "connection_leak",
        "connection_pool_exhaustion",
        "db_connection_exhaustion",
        "resource_leak",
    ],
}

# Share of charges that use the leaking check, in percent
SEVERITIES = {
    "low": {"percent": (7, 9)},
    "medium": {"percent": (10, 14)},
    "high": {"percent": (20, 30)},
}

SERVICE = "payments"
SETTING = "quick_charge_check_percent"


def choose(rng: random.Random, severity: str) -> dict:
    return {"percent": rng.randint(*SEVERITIES[severity]["percent"])}


def apply(settings: dict) -> None:
    internal.change(SERVICE, {SETTING: settings["percent"]})


def keep(settings: dict) -> None:
    internal.ensure(SERVICE, {SETTING: settings["percent"]})


def undo() -> None:
    # Restart only if the check is on: only a new process gets the leaked
    # connections back. A stopped or restarting container has a fresh pool
    # and its defaults already
    if not internal.running(SERVICE):
        return
    try:
        if internal.answer(SERVICE, internal.read).get(SETTING, 0) == 0:
            return
    except RuntimeError:
        pass  # still can't tell: restart to be sure
    internal.restart(SERVICE)
