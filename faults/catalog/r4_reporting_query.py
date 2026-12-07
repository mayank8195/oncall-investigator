"""R4: a finance report runs a slow, perfectly normal query every few minutes.

A "finance-report" session, as a reporting dashboard would open, sums revenue
per merchant and month over every paid order: a full scan of the 8 million
orders, about 5 s, repeated every 2-4 minutes. It runs on one worker (no
parallel query), so Postgres keeps its second CPU for orders' own queries.

In Postgres's metrics it looks like a database in trouble: rows read by full
scans of the orders table jump from none to 8 million a run (the counter a
missing index raises, F01), Postgres's CPU triples (0.03 to 0.1, one-minute
average), and an active query runs for seconds. Orders' latency does not move
and no alert fires (measured 7 Dec 2026). Tests blaming the database by default.

Started as a shell loop in the Postgres container, like F10's batch job;
undo stops the loop and ends any report still running.
"""

import random

from faults import postgres

ID = "R4"
TITLE = "Slow but normal reporting query in Postgres"

APP = "finance-report"  # how the session appears in Postgres
PID_FILE = "/tmp/finance-report.pid"
INTERVAL_SECONDS = (120, 240)
REPORT = (
    "SELECT merchant_id, date_trunc('month', created_at) AS month,"
    " count(*) AS orders, sum(amount_paise) AS revenue_paise"
    " FROM orders WHERE status = 'paid' GROUP BY 1, 2 ORDER BY 1, 2"
)


def choose(rng: random.Random, incident) -> dict:
    return {"interval_seconds": rng.randint(*INTERVAL_SECONDS)}


def apply(settings: dict) -> None:
    undo()  # a loop left from an interrupted run
    postgres.repeat(
        "orders",
        "orders",
        APP,
        settings["interval_seconds"],
        PID_FILE,
        "SET max_parallel_workers_per_gather = 0",
        REPORT,
    )


def undo() -> None:
    # The loop first, so it starts no new report; then the report it left running
    postgres.stop_recorded(PID_FILE, "sh")
    postgres.run(
        "postgres",
        "postgres",
        "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
        f" WHERE application_name = '{APP}'",
    )
