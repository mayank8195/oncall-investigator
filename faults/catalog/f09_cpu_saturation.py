"""F09: orders burns its CPU on every product list.

Orders ranks the product list by a popularity score refined over a number of
iterations (the runtime setting ranking_iterations, app/ranking.py; 0, off, by
default). This fault turns the number up. Each iteration is plain Python over
200 products (about 12 ms per 1,000 iterations, measured in the container),
on every product list, 5.85 a second at the steady load. Orders has 1 CPU, and
uses about 0.12 of it without the fault. One Python
process runs one thread of Python at a time, so every endpoint queues behind
the ranking: latency rises everywhere in orders while its CPU sits at the
limit.

  low     10,300-10,800 iterations: CPU at the limit, p95 2-5 s, almost no
          errors (measured at 10,786: HighLatency fired at 180 s, 0.5% errors
          at most; at 8,072 CPU was 68% busy, p95 0.23 s, no alert)
  medium  11,300-11,800: between the two
  high    14,000-16,000: more than the CPU can give: the queue grows without
          end and requests fail (measured at 14,161: every gateway request
          failing within 2 minutes, HighErrorRatio at 120 s)

The steep step from "68% busy, fine" to "at the limit, seconds of delay" is
how CPU saturation behaves: waiting grows sharply as a CPU nears full.

The setting lives in orders' memory, so a restart turns it off; keep() puts it
back, as a real slow code path would still be there after a restart.
"""

import random

from faults import internal

ID = "F09"
TITLE = "CPU saturation: orders burns its CPU on every product list"
OWNER = "orders"
FAILURE_MODE = "cpu_saturation"
ALIASES = {
    "owner": ["orders-service"],
    "failure_mode": ["cpu_exhaustion", "cpu_throttling", "high_cpu", "slow_code_path"],
}

SEVERITIES = {
    "low": {"iterations": (10300, 10800)},
    "medium": {"iterations": (11300, 11800)},
    "high": {"iterations": (14000, 16000)},
}

SERVICE = "orders"
SETTING = "ranking_iterations"


def choose(rng: random.Random, severity: str) -> dict:
    return {"iterations": rng.randint(*SEVERITIES[severity]["iterations"])}


def apply(settings: dict) -> None:
    internal.change(SERVICE, {SETTING: settings["iterations"]})


def keep(settings: dict) -> None:
    internal.ensure(SERVICE, {SETTING: settings["iterations"]})


def undo() -> None:
    internal.put_back(SERVICE, {SETTING: 0})
