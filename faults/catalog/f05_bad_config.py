"""F05: a config deploy gives the gateway too short a time limit for orders.

The gateway waits DOWNSTREAM_TIMEOUT_SECONDS (5 s by default) for orders. This
fault deploys the gateway with a much lower value, as an engineer might when
trying to "fail fast". Orders stays healthy and keeps answering at its usual
speed, but the gateway gives up first on every request slower than the new
limit and answers 504. So the errors start exactly at the deploy, the gateway
logs "orders timed out", and orders' own metrics show nothing wrong.

Measured on 5 Dec 2026 under the steady load: payments (pay requests, about 1
in 12) take 50 to 250 ms at the gateway; everything else finishes within
25 ms, half within 10 ms. So:
  low     40-50 ms: nearly every pay request fails, about 8% of all requests
  medium  20-30 ms: every pay request and the slowest of the rest, about 10%
  high    8-12 ms: around half of all requests fail
Each is above the 5% that fires HighErrorRatio on the gateway.
"""

import random

from faults import deploys

ID = "F05"
TITLE = "Bad config deploy: the gateway's time limit for orders is too short"
OWNER = "gateway"
FAILURE_MODE = "bad_config"
ALIASES = {
    "owner": ["api-gateway"],
    "failure_mode": [
        "config_change",
        "misconfiguration",
        "bad_deploy",
        "timeout_misconfigured",
    ],
}

# The new time limit, in milliseconds
SEVERITIES = {
    "low": {"timeout_ms": (40, 50)},
    "medium": {"timeout_ms": (20, 30)},
    "high": {"timeout_ms": (8, 12)},
}

SERVICE = "gateway"
SETTING = "DOWNSTREAM_TIMEOUT_SECONDS"


def choose(rng: random.Random, severity: str) -> dict:
    return {
        "timeout_ms": rng.randint(*SEVERITIES[severity]["timeout_ms"]),
        "author": rng.choice(deploys.AUTHORS),
    }


def apply(settings: dict) -> None:
    deploys.ship(
        SERVICE,
        {SETTING: f"{settings['timeout_ms'] / 1000:g}"},
        version=deploys.changefeed.next_patch(deploys.current_version(SERVICE)),
        message="Fail fast when orders is slow: tighten the downstream timeout",
        author=settings["author"],
    )


def undo() -> None:
    deploys.roll_back(
        SERVICE, SETTING, "Roll back the downstream timeout to the default"
    )
