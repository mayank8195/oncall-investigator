"""The metrics the agent may ask for, and how a series is summarized (D66, D67).

A fixed catalog, not free PromQL: each answer can be stored in a snapshot and
replayed, and the agent can't write a wrong query. The queries are the ones
the dashboards use, already checked against live data in Phase 2. Each one
takes a target (a service, a database, the cache), checked against its list
before it goes anywhere near PromQL.

The bank is another company's API: as in real life, only our side of the
calls to it is visible (outbound_* on payments), never the bank's own metrics
(D78).
"""

import math
import statistics
from dataclasses import dataclass
from datetime import datetime
from string import Template

from app.source import Series

SERVICES = {name: name for name in ("gateway", "orders", "payments")}
CONTAINERS = SERVICES | {"postgres": "postgres", "redis": "redis"}
DATABASES = {"orders-db": "orders", "payments-db": "payments"}
PAYMENTS = {"payments": "payments"}
# Redis queries are wrapped in sum(): it drops the exporter's own labels
# (instance="redis-exporter:9121"), which are monitoring plumbing, not evidence
REDIS = {"redis": ""}
# Only these have a CPU limit; for the others "throttled" is 0 out of 0
CPU_LIMITED = {name: name for name in ("orders", "payments", "postgres")}

# Requests answered with a 5xx out of all requests. "or ... * 0" gives 0, not
# no data, while nothing fails
_ERRORS = """(sum by ($by) (rate(http_server_request_duration_seconds_count{job="$target", http_response_status_code=~"5.."}[1m]))
 or sum by ($by) (rate(http_server_request_duration_seconds_count{job="$target"}[1m])) * 0)
/ sum by ($by) (rate(http_server_request_duration_seconds_count{job="$target"}[1m]))"""


def _live(selector: str) -> str:
    """The sum over a service's running copy only.

    A service pushes its metrics, so Prometheus can't tell when it dies: it
    repeats the last value for 5 minutes. While payments restarted every 20
    seconds, a plain sum added up nine dead copies, and showed a 403 MB heap
    holding 1.6 GB. The running copy is the one heard from last (each service
    runs as one copy). Rates don't need this: a dead copy's rate ends by itself.
    """
    return (
        f"sum({selector} and on (instance) "
        f"topk(1, max by (instance) (timestamp({selector}))))"
    )


@dataclass(frozen=True)
class Metric:
    name: str
    description: str
    unit: str
    # The smallest change worth reporting: below it, a shift is noise
    floor: float
    targets: dict[str, str]  # what the agent says -> the label value in the query
    template: str

    def query(self, target: str) -> str:
        if target not in self.targets:
            raise ValueError(f"{self.name} is measured for: {', '.join(self.targets)}")
        return Template(self.template).substitute(target=self.targets[target])


def _metric(name, description, unit, floor, targets, template, by=""):
    return Metric(
        name,
        description,
        unit,
        floor,
        targets,
        Template(template).safe_substitute(by=by),
    )


CATALOG = {
    metric.name: metric
    for metric in [
        # What callers feel, per service
        _metric(
            "request_rate",
            "Requests answered per second",
            "requests/s",
            1,
            SERVICES,
            'sum(rate(http_server_request_duration_seconds_count{job="$target"}[1m]))',
        ),
        _metric(
            "error_ratio",
            "Share of requests answered with a 5xx",
            "ratio",
            0.01,
            SERVICES,
            _ERRORS,
        ),
        _metric(
            "error_ratio_by_route",
            "Share of requests answered with a 5xx, per route",
            "ratio",
            0.01,
            SERVICES,
            _ERRORS,
            by="http_route",
        ),
        _metric(
            "latency_p95",
            "95th percentile of request duration",
            "seconds",
            0.05,
            SERVICES,
            'histogram_quantile(0.95, sum by (le) (rate(http_server_request_duration_seconds_bucket{job="$target"}[1m])))',
        ),
        _metric(
            "latency_p95_by_route",
            "95th percentile of request duration, per route",
            "seconds",
            0.05,
            SERVICES,
            'histogram_quantile(0.95, sum by (http_route, le) (rate(http_server_request_duration_seconds_bucket{job="$target"}[1m])))',
        ),
        _metric(
            "requests_in_progress",
            "Requests being handled right now",
            "requests",
            1,
            SERVICES,
            _live('http_server_active_requests{job="$target"}'),
        ),
        # The service's calls to the services and APIs it depends on
        _metric(
            "outbound_latency_p95",
            "95th percentile of the service's calls to others, per called host",
            "seconds",
            0.05,
            SERVICES,
            'histogram_quantile(0.95, sum by (server_address, le) (rate(http_client_request_duration_seconds_bucket{job="$target"}[1m])))',
        ),
        _metric(
            "outbound_error_ratio",
            "Share of the service's calls to others that failed (error status or no answer), per called host",
            "ratio",
            0.01,
            SERVICES,
            """(sum by (server_address) (rate(http_client_request_duration_seconds_count{job="$target", error_type!=""}[1m]))
 or sum by (server_address) (rate(http_client_request_duration_seconds_count{job="$target"}[1m])) * 0)
/ sum by (server_address) (rate(http_client_request_duration_seconds_count{job="$target"}[1m]))""",
        ),
        # Containers: services, the database server and the cache
        _metric(
            "cpu_cores",
            "CPU used, in cores",
            "cores",
            0.05,
            CONTAINERS,
            'sum(rate(container_cpu_usage_nanoseconds_total{compose_service="$target"}[1m])) / 1e9',
        ),
        _metric(
            "cpu_throttled_ratio",
            "Share of CPU periods in which the container was held back at its CPU limit",
            "ratio",
            0.05,
            CPU_LIMITED,
            """sum(rate(container_cpu_throttling_data_throttled_periods_total{compose_service="$target"}[1m]))
/ sum(rate(container_cpu_throttling_data_periods_total{compose_service="$target"}[1m]))""",
        ),
        _metric(
            "memory_bytes",
            "Memory used by the container",
            "bytes",
            10e6,
            CONTAINERS,
            'sum(container_memory_usage_total_bytes{compose_service="$target"})',
        ),
        _metric(
            "memory_share_of_limit",
            "Memory used, as a share of the container's memory limit",
            "ratio",
            0.05,
            {"orders": "orders", "payments": "payments"},
            """sum(container_memory_usage_total_bytes{compose_service="$target"})
/ sum(container_memory_usage_limit_bytes{compose_service="$target"})""",
        ),
        _metric(
            "restart_count",
            "How many times Docker has restarted the container",
            "restarts",
            1,
            CONTAINERS,
            'sum(container_restarts_total{compose_service="$target"})',
        ),
        # The payments JVM
        _metric(
            "gc_time_ratio",
            "Share of time the JVM spent collecting garbage",
            "ratio",
            0.02,
            PAYMENTS,
            'sum(rate(jvm_gc_duration_seconds_sum{job="$target"}[1m]))',
        ),
        _metric(
            "gc_per_second",
            "Garbage collections per second",
            "collections/s",
            1,
            PAYMENTS,
            'sum(rate(jvm_gc_duration_seconds_count{job="$target"}[1m]))',
        ),
        _metric(
            "heap_used_bytes",
            "JVM heap in use",
            "bytes",
            10e6,
            PAYMENTS,
            _live('jvm_memory_used_bytes{job="$target", jvm_memory_type="heap"}'),
        ),
        _metric(
            "heap_after_gc_bytes",
            "JVM heap still in use right after the last collection (live data)",
            "bytes",
            10e6,
            PAYMENTS,
            _live(
                'jvm_memory_used_after_last_gc_bytes{job="$target", jvm_memory_type="heap"}'
            ),
        ),
        # Each service's pool of database connections
        _metric(
            "pool_connections_used",
            "Database connections taken from the service's pool",
            "connections",
            1,
            {"orders": "orders", "payments": "payments"},
            _live('db_client_connections_usage{job="$target", state="used"}'),
        ),
        _metric(
            "pool_requests_waiting",
            "Requests waiting for a connection from the pool",
            "requests",
            1,
            PAYMENTS,
            _live('db_client_connections_pending_requests{job="$target"}'),
        ),
        _metric(
            "pool_wait_p95",
            "95th percentile of the wait for a connection from the pool",
            "seconds",
            0.05,
            PAYMENTS,
            'histogram_quantile(0.95, sum by (le) (rate(db_client_connections_wait_time_milliseconds_bucket{job="$target"}[1m]))) / 1000',
        ),
        # Each database, as Postgres sees it
        _metric(
            "db_connections",
            "Connections to the database, per state",
            "connections",
            1,
            DATABASES,
            'sum by (state) (pg_stat_activity_count{datname="$target", state=~"active|idle|idle in transaction"})',
        ),
        _metric(
            "db_longest_transaction",
            "Age of the oldest open transaction",
            "seconds",
            1,
            DATABASES,
            'max(pg_stat_activity_max_tx_duration{datname="$target"})',
        ),
        _metric(
            "db_locks",
            "Locks held in the database",
            "locks",
            1,
            DATABASES,
            'sum(pg_locks_count{datname="$target"})',
        ),
        _metric(
            "db_commits_per_second",
            "Transactions committed per second",
            "transactions/s",
            1,
            DATABASES,
            'sum(rate(pg_stat_database_xact_commit{datname="$target"}[1m]))',
        ),
        _metric(
            "db_rollbacks_per_second",
            "Transactions rolled back per second",
            "transactions/s",
            1,
            DATABASES,
            'sum(rate(pg_stat_database_xact_rollback{datname="$target"}[1m]))',
        ),
        _metric(
            "db_rows_read_by_full_scans",
            "Rows read per second by scans of whole tables, per table",
            "rows/s",
            1000,
            DATABASES,
            'sum by (relname) (rate(pg_stat_user_tables_seq_tup_read{datname="$target"}[1m]))',
        ),
        _metric(
            "db_index_scans",
            "Index scans per second, per table",
            "scans/s",
            1,
            DATABASES,
            'sum by (relname) (rate(pg_stat_user_tables_idx_scan{datname="$target"}[1m]))',
        ),
        # The cache
        _metric(
            "cache_commands_per_second",
            "Commands Redis handled per second",
            "commands/s",
            1,
            REDIS,
            "sum(rate(redis_commands_processed_total[1m]))",
        ),
        _metric(
            "cache_hit_ratio",
            "Share of lookups that found the key",
            "ratio",
            0.05,
            REDIS,
            """sum(rate(redis_keyspace_hits_total[1m]))
/ (sum(rate(redis_keyspace_hits_total[1m])) + sum(rate(redis_keyspace_misses_total[1m])))""",
        ),
        _metric(
            "cache_connected_clients",
            "Clients connected to Redis",
            "clients",
            1,
            REDIS,
            "sum(redis_connected_clients)",
        ),
    ]
}


# The shortest stretch counted as a level of its own: one minute of points
_MIN_SEGMENT = 4


@dataclass(frozen=True)
class Change:
    at: datetime  # the first point at the new level
    before: float  # the typical value before it
    after: float  # and after it


@dataclass(frozen=True)
class Summary:
    """A series in a few numbers: what a person reads off a graph."""

    labels: dict[str, str]
    first: datetime  # the first point with data: later than the window's start if it began late
    last: datetime  # the last: earlier than the window's end if it went quiet
    typical: float  # the median
    low: tuple[datetime, float]
    high: tuple[datetime, float]
    latest: float
    change: Change | None


def summarize(series: Series, floor: float) -> Summary | None:
    """None when the series has no data in the window."""
    # Prometheus answers NaN where there was nothing to compute (a p95 with no requests)
    points = [(time, value) for time, value in series.points if math.isfinite(value)]
    if not points:
        return None
    values = [value for _, value in points]
    return Summary(
        labels=series.labels,
        first=points[0][0],
        last=points[-1][0],
        typical=statistics.median(values),
        low=min(points, key=lambda point: point[1]),
        high=max(points, key=lambda point: point[1]),
        latest=values[-1],
        change=_change(points, floor),
    )


def _change(points: list[tuple[datetime, float]], floor: float) -> Change | None:
    """The single biggest shift in level, if it is bigger than the floor and the noise.

    Tries every split into a before and an after, and keeps the one where both
    sides sit closest to their own mean (least squares): for a step, that is
    the step. Running sums keep it to one pass.
    """
    values = [value for _, value in points]
    n = len(values)
    if n < 2 * _MIN_SEGMENT:
        return None
    sums, squares = [0.0], [0.0]
    for value in values:
        sums.append(sums[-1] + value)
        squares.append(squares[-1] + value * value)

    def spread(i: int, j: int) -> float:
        # Sum of squared distances from the mean of values[i:j]
        total = sums[j] - sums[i]
        return squares[j] - squares[i] - total * total / (j - i)

    # Every split is tried, then a side shorter than a minute is refused. Trying
    # only splits with a minute on each side would, for a jump in the last 45 s,
    # pick the split just before it and mix old values into the "after"
    split = min(range(1, n), key=lambda k: spread(0, k) + spread(k, n))
    if min(split, n - split) < _MIN_SEGMENT:
        return None
    before = statistics.median(values[:split])
    after = statistics.median(values[split:])
    # Noise: how far values before the split usually sit from their median
    # (median absolute deviation, scaled to match a standard deviation)
    noise = 1.4826 * statistics.median(abs(value - before) for value in values[:split])
    if abs(after - before) < max(floor, 3 * noise):
        return None
    return Change(at=points[split][0], before=before, after=after)
