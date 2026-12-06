"""F01: the index behind "list a customer's orders" is gone.

Listing a customer's recent orders filters on orders.customer_email, which an
index makes instant (0.2 ms). This fault drops that index, as a careless change
made straight on the database would: no deploy, so nothing in the change feed.
Every list then reads all 8 million orders (D57). Postgres has 2 CPUs; the
scans need more than that, so every query on the server queues for CPU:

  orders and the gateway slow down to seconds (p95 6-7 s, measured), then fail
  as statements reach orders' 2 s limit (D58); payments slows too, since it
  shares the database. The clues: slow database spans on the orders query,
  full scans of orders in Postgres's statistics, Postgres's CPU at its limit,
  and the index's own statistics gone.

A missing index has no strength: it is there or it is not, so every severity
is the same. reset rebuilds it without blocking writes (about 25 s under load).
"""

import random

from faults import postgres

ID = "F01"
TITLE = "Missing index: listing a customer's orders reads the whole table"
OWNER = "orders-db"
FAILURE_MODE = "slow_query"
ALIASES = {
    "owner": ["postgres", "orders-database", "database"],
    "failure_mode": [
        "missing_index",
        "full_table_scan",
        "database_cpu_saturation",
        "database_overload",
    ],
}

# Nothing to pick: see above
SEVERITIES = {"low": {}, "medium": {}, "high": {}}

INDEX = "ix_orders_customer_email"


def choose(rng: random.Random, severity: str) -> dict:
    return {}


def apply(settings: dict) -> None:
    # CONCURRENTLY: no lock that would block requests while it is dropped
    postgres.run("orders", "orders", f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")


def undo() -> None:
    # "t": there and usable; "f": a rebuild was interrupted, leaving an
    # invalid index Postgres ignores; "": not there
    state = postgres.run(
        "orders",
        "orders",
        f"SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass('{INDEX}')",
    )
    if state == "t":
        return
    if state == "f":
        postgres.run("orders", "orders", f"DROP INDEX CONCURRENTLY {INDEX}")
    postgres.run(
        "orders",
        "orders",
        f"CREATE INDEX CONCURRENTLY {INDEX} ON orders (customer_email)",
        timeout=600,
    )
