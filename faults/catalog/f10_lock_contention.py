"""F10: a batch job locks product rows and stalls, so new orders wait.

A "catalog-sync" job opens a transaction, locks a share of the products with
SELECT ... FOR UPDATE, and then hangs without finishing, as a job does that
waits on an outside service while holding its transaction: Postgres shows it
as "idle in transaction" for as long as the fault lasts.

Creating an order checks that its product exists (the foreign key), which
needs a shared lock on that product's row, and FOR UPDATE blocks it. So orders
for a locked product wait until orders' 2 s statement limit cancels them
(D58): "canceling statement due to statement timeout" in orders' logs, a 500,
passed on by the gateway. Everything else keeps working. Measured with half
the products locked: about 10% of gateway requests failed, p95 1.8 s.

Order creation is about 23% of gateway requests (loadgen/steady.js), and the
load picks products evenly, so the failing share is about 0.23 x locked share:
  low     25-35% of products: about 6-8% of requests fail, p95 about 2 s
  medium  45-60%: about 10-14%
  high    80-95%: about 18-22%
Each fires HighErrorRatio and HighLatency. reset ends the job's session, which
releases its locks; orders recovers by itself within about 30 s (measured).
"""

import random
import time

from faults import postgres

ID = "F10"
TITLE = "Lock contention: a stalled batch job holds product rows, blocking new orders"
OWNER = "orders-db"
FAILURE_MODE = "lock_contention"
ALIASES = {
    "owner": ["postgres", "orders-database", "database", "catalog-sync"],
    "failure_mode": [
        "row_locks",
        "blocked_queries",
        "long_running_transaction",
        "idle_in_transaction",
    ],
}

# Share of the 200 products the job locks, in percent
SEVERITIES = {
    "low": {"locked_percent": (25, 35)},
    "medium": {"locked_percent": (45, 60)},
    "high": {"locked_percent": (80, 95)},
}

APP = "catalog-sync"  # how the job's session appears in Postgres
# How long the stalled job would hold on by itself; reset ends it long before
HOLD_SECONDS = 43200
# Where the job's waiting process writes its process ID, so undo can stop
# exactly that process. Never stop processes by matching their command line
# here: `pkill -f` once hit a Postgres server process, and Postgres treats any
# such kill as a crash and restarts every connection (found 6 Dec 2026)
PID_FILE = "/tmp/catalog-sync.pid"


def choose(rng: random.Random, severity: str) -> dict:
    return {"locked_percent": rng.randint(*SEVERITIES[severity]["locked_percent"])}


def apply(settings: dict) -> None:
    undo()  # a job left from an interrupted run would hold different rows
    postgres.start(
        "orders",
        "orders",
        APP,
        "BEGIN",
        "SELECT count(*) FROM (SELECT id FROM products"
        f" WHERE id % 100 < {settings['locked_percent']} FOR UPDATE) AS locked",
        # psql runs a shell command while the transaction stays open, so the
        # session sits "idle in transaction", holding its locks. exec makes
        # the recorded ID ($$, the shell's) the sleep's own
        f"\\! echo $$ > {PID_FILE}; exec sleep {HOLD_SECONDS}",
    )
    # Started in the background: check it really holds its locks
    for _ in range(10):
        held = postgres.run(
            "orders",
            "orders",
            "SELECT count(*) FROM pg_stat_activity"
            f" WHERE application_name = '{APP}' AND state = 'idle in transaction'",
        )
        if held == "1":
            return
        time.sleep(1)
    raise RuntimeError(f"the {APP} session did not start holding its locks")


def undo() -> None:
    # Ending the session rolls its transaction back, which releases the locks
    postgres.run(
        "postgres",
        "postgres",
        "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
        f" WHERE application_name = '{APP}'",
    )
    # psql is still waiting out its sleep in the container: stop that one
    # process, if it is still there and still a sleep; then psql exits
    postgres.shell(
        f"if [ -f {PID_FILE} ]; then pid=$(cat {PID_FILE});"
        ' [ "$(cat /proc/$pid/comm 2>/dev/null)" = sleep ] && kill "$pid";'
        f" rm -f {PID_FILE}; fi; true"
    )
