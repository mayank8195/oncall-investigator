"""F06: orders loses its cache. Redis is fine, but orders can no longer reach it.

Orders reaches Redis only through the proxy (hostname cache). This fault adds a
toxic there that lets nothing through: each connection hangs, and is closed
after a while, as a broken network path or a failing-over cache would. Redis
itself stays healthy, and the Redis exporter (which connects to it directly)
keeps reporting so; only orders is cut off (D55).

Orders treats the cache as optional: every Redis call that fails is logged as
a warning ("cache read failed, using the database") and the product list comes
from the database instead. So nothing fails; the cost is time. Each product
list makes two Redis calls (read, then write back), and each waits until the
connection is closed or orders gives up after 1 s (CACHE_TIMEOUT_SECONDS, D56):
  low     closed after 300-500 ms: product lists about 0.6-1 s slower
  medium  closed after 600-900 ms: about 1.2-1.8 s slower
  high    never closed: orders waits its full 1 s twice, about 2 s slower
Product lists are about a third of gateway requests, so the gateway's and
orders' p95 rise above the 500 ms that fires HighLatency. Database queries
for products rise too, since every list now comes from Postgres.
"""

import random

from faults import toxiproxy

ID = "F06"
TITLE = "Cache unavailable: orders cannot reach Redis"
OWNER = "redis"
FAILURE_MODE = "cache_unavailable"
ALIASES = {
    "owner": ["cache", "redis-cache"],
    "failure_mode": ["cache_down", "cache_outage", "network_partition"],
}

# How long each connection hangs before the proxy closes it, in milliseconds.
# 0 means never: the caller's own time limit ends the wait
SEVERITIES = {
    "low": {"hang_ms": (300, 500)},
    "medium": {"hang_ms": (600, 900)},
    "high": {"hang_ms": (0, 0)},
}

PROXY = "cache"  # the route's name in compose/toxiproxy.json
TOXIC = "timeout_upstream"


def choose(rng: random.Random, severity: str) -> dict:
    return {"hang_ms": rng.randint(*SEVERITIES[severity]["hang_ms"])}


def apply(settings: dict) -> None:
    # A toxic left from an interrupted run would make Toxiproxy refuse the new one
    toxiproxy.remove_toxic(PROXY, TOXIC)
    # On the traffic towards Redis: requests are held, so no answer ever comes
    toxiproxy.add_toxic(
        PROXY, TOXIC, "timeout", {"timeout": settings["hang_ms"]}, stream="upstream"
    )


def undo() -> None:
    toxiproxy.remove_toxic(PROXY, TOXIC)
