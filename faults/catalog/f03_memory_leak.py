"""F03: orders leaks memory, slows down as it grows, and is killed, again and again.

Orders keeps a sample of the lists it serves for offline checks (the runtime
setting response_sample_rate, app/sampling.py; 0, off, by default), in a
buffer nothing ever empties. Before sampling, each list request also
fingerprints every sample kept so far, to skip duplicates that never occur.
This fault turns sampling on. So, together:

  memory climbs, about 25 MB a minute with every list sampled (measured);
  every list request gets slower in step with it, until orders' 1 CPU is
  saturated and requests queue (HighLatency, then gateway errors);
  at the 256 MB limit the kernel kills orders (an OOM kill: "oom", "die",
  "start" in the change feed). Docker restarts it at once with its settings
  back at their defaults, memory and latency drop, keep() turns sampling on
  again, and the climb repeats: a sawtooth in memory and latency together.

The share of lists sampled sets the speed:
  low     60-70%
  medium  80-90%
  high    100%
A leak needs time to build, so its first alert comes later than other faults'
(measured: MEASUREMENTS.md).

undo restarts orders: turning sampling off doesn't give the memory back.
"""

import random

from faults import internal

ID = "F03"
TITLE = "Memory leak: orders keeps every sampled response, until it is killed"
OWNER = "orders"
FAILURE_MODE = "memory_leak"
ALIASES = {
    "owner": ["orders-service"],
    "failure_mode": ["oom", "out_of_memory", "unbounded_buffer", "memory_exhaustion"],
}

# Share of lists sampled, in percent
SEVERITIES = {
    "low": {"sample_percent": (60, 70)},
    "medium": {"sample_percent": (80, 90)},
    "high": {"sample_percent": (100, 100)},
}

SERVICE = "orders"
SETTING = "response_sample_rate"


def choose(rng: random.Random, severity: str) -> dict:
    return {"sample_percent": rng.randint(*SEVERITIES[severity]["sample_percent"])}


def apply(settings: dict) -> None:
    internal.change(SERVICE, {SETTING: settings["sample_percent"] / 100})


def keep(settings: dict) -> None:
    internal.ensure(SERVICE, {SETTING: settings["sample_percent"] / 100})


def undo() -> None:
    # Restart only if sampling is on: a fresh process has its memory back and
    # its settings at the defaults. A stopped or restarting container has
    # its defaults already
    if not internal.running(SERVICE):
        return
    try:
        if internal.answer(SERVICE, internal.read).get(SETTING, 0.0) == 0.0:
            return
    except RuntimeError:
        pass  # still can't tell: restart to be sure
    internal.restart(SERVICE)
