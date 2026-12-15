"""F07: the external bank answers slowly.

Payments reaches the bank only through Toxiproxy. This fault adds a toxic there
that holds back every answer from the bank, so no service changes: payments
simply waits longer for each charge, and orders and the gateway wait behind it.

The time limits decide what callers see. Payments gives up on the bank after
3 s (bank.read-timeout-ms) and answers 504; orders passes the 504 on, and so
does the gateway. So:
  low, medium   delay under 3 s: payments, orders and the gateway get slower,
                nothing fails
  high          delay over 3 s: every bank call times out, so every payment
                fails with a 504 after 3 s

About one gateway request in twelve is a payment (loadgen/steady.js), more than
the 5% that p95 latency can hide, so the gateway's p95 rises with the delay.
"""

import random

from faults import toxiproxy

ID = "F07"
TITLE = "Slow external dependency: the bank answers slowly"
OWNER = "mock-bank"
FAILURE_MODE = "dependency_latency"
ALIASES = {
    # bank-api: the name the investigator's report uses, the only one it ever sees
    "owner": ["bank-api", "bank", "external-bank"],
    "failure_mode": ["slow_dependency", "upstream_latency", "third_party_latency"],
}

# Extra delay on each answer from the bank, in milliseconds
SEVERITIES = {
    "low": {"delay_ms": (800, 1500)},
    "medium": {"delay_ms": (1800, 2500)},
    "high": {"delay_ms": (3500, 5000)},
}

PROXY = "bank"  # the route's name in compose/toxiproxy.json
TOXIC = "latency_downstream"


def choose(rng: random.Random, severity: str) -> dict:
    delay = rng.randint(*SEVERITIES[severity]["delay_ms"])
    # Each answer is held back by delay plus or minus up to a tenth, so the
    # latency spreads like a real slow service's instead of one flat line
    return {"delay_ms": delay, "jitter_ms": delay // 10}


def apply(settings: dict) -> None:
    # A toxic left from an interrupted run would make Toxiproxy refuse the new one
    toxiproxy.remove_toxic(PROXY, TOXIC)
    toxiproxy.add_toxic(
        PROXY,
        TOXIC,
        "latency",
        {"latency": settings["delay_ms"], "jitter": settings["jitter_ms"]},
    )


def undo() -> None:
    toxiproxy.remove_toxic(PROXY, TOXIC)
