"""C2: a 20-second slowdown that is over before anyone looks.

Toxiproxy holds back answers on one route for 20 seconds, then lets go: the
bank's answers (pay requests slow down) or the cache's (product lists slow
down), picked by the seed so the place of the blip says nothing. Both stay
under the callers' time limits (payments waits 3 s for the bank, orders 1 s
for Redis), so nothing fails; latency jumps, then comes back by itself.

Measured: the cache's blip took gateway's and orders' p95 to 0.7 s; the
bank's took payments' p95 to 2.3 s (too few pay requests in 20 s to move the
gateway's). HighLatency was pending for about a minute and never fired: it
needs 2 minutes. So the investigation starts from the same customers' report
as C1, by when everything is normal again. The right answer is a transient
issue that has already resolved.
"""

import random
import time

from faults import toxiproxy

ID = "C2"
TITLE = "Transient spike: 20 seconds of latency that resolves by itself"
# The answers the scorer accepts (PROJECT.md 7.4)
EXPECTED_STATUS = ("transient",)
TRIGGER = "Customers report that the shop is slow."

SECONDS = 20
# Extra delay per answer, in milliseconds, for each route in compose/toxiproxy.json.
# Product lists make two Redis calls, so the cache's delay counts twice
DELAY_MS = {"bank": (1500, 2500), "cache": (300, 600)}
TOXIC = "latency_downstream"


def choose(rng: random.Random, severity: str) -> dict:
    route = rng.choice(sorted(DELAY_MS))
    return {"route": route, "delay_ms": rng.randint(*DELAY_MS[route])}


def apply(settings: dict) -> None:
    toxiproxy.remove_toxic(settings["route"], TOXIC)
    toxiproxy.add_toxic(
        settings["route"], TOXIC, "latency", {"latency": settings["delay_ms"]}
    )
    time.sleep(SECONDS)
    toxiproxy.remove_toxic(settings["route"], TOXIC)


def undo() -> None:
    for route in DELAY_MS:
        toxiproxy.remove_toxic(route, TOXIC)
