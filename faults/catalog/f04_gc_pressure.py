"""F04: payments spends its time collecting garbage.

Payments can look up what a card is (issuer, scheme, country) in a card-range
list (IssuerLookup, the runtime setting issuer_lookup_ranges: the number of
ranges; 0, off, by default). The lookup builds the whole list again each time
it is asked, and a charge asks three times: millions of small objects per
charge, alive while the collector runs, so it has to copy them. This fault
turns the lookup on, with a list of a size picked per severity.

Payments has 1 CPU and a 403 MB heap (G1, D51 and D62). With the lookup on,
the collector runs 10-20 times a second and takes a third or more of the time,
and every charge waits behind it: payments' latency rises and jumps about,
while its error rate stays at zero. Charges that overlap hold a list each, so
past a point they pile up and the heap runs out: the JVM exits
(ExitOnOutOfMemoryError), Docker restarts it, and keep() turns the lookup on
again, so it runs out again: a crash loop. Measured:
  low     1.3-1.4M ranges: GC 35-46% of the time, p95 0.7-1.7 s, no errors,
          HighLatency on payments at 133 s (1.31M; at 1M it was pending but
          never fired)
  medium  1.5-1.65M: much the same, a little worse (1.5M: HighLatency at 135 s)
  high    1.9-2.1M: the heap runs out within a minute, then again and again
          (1.96M: 4 restarts in 4 minutes, exit code 3); payments fails while
          it restarts. Each restart starts the latency alert's 2 minutes
          over, so the first alert came later than low's: 210 s

undo turns the lookup off; the heap recovers by itself, no restart needed.
"""

import random

from faults import internal

ID = "F04"
TITLE = "Garbage-collection pressure: payments rebuilds a big list on every charge"
OWNER = "payments"
FAILURE_MODE = "gc_pressure"
ALIASES = {
    "owner": ["payments-service", "payments-jvm"],
    "failure_mode": [
        "garbage_collection",
        "gc_thrashing",
        "excessive_allocation",
        "heap_exhaustion",
    ],
}

# Ranges in the card-range list, built three times per charge
SEVERITIES = {
    "low": {"ranges": (1_300_000, 1_400_000)},
    "medium": {"ranges": (1_500_000, 1_650_000)},
    "high": {"ranges": (1_900_000, 2_100_000)},
}

SERVICE = "payments"
SETTING = "issuer_lookup_ranges"


def choose(rng: random.Random, severity: str) -> dict:
    return {"ranges": rng.randint(*SEVERITIES[severity]["ranges"])}


def apply(settings: dict) -> None:
    internal.change(SERVICE, {SETTING: settings["ranges"]})


def keep(settings: dict) -> None:
    internal.ensure(SERVICE, {SETTING: settings["ranges"]})


def undo() -> None:
    internal.put_back(SERVICE, {SETTING: 0})
