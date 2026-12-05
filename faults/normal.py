"""Is the system normal? Every container up and healthy, and no alert firing or about to fire.

Checked from the outside, the way an operator would: Docker's view of the
containers, and Prometheus's alerts. The ALERTS series holds one entry per alert
that is pending (its condition is true, its "for" time not yet over) or firing.
The alert rules already cover the key metrics (errors, latency, saturation), and
an alert clears only once its metric is back under the threshold, so "no
alerts" means the metrics are back to normal too.
"""

import json
import os
import subprocess
import time
import urllib.parse

from changefeed.deploy import COMPOSE
from faults import api

PROMETHEUS = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:9090")

# Run once when the system starts, then exit; exited with code 0 is normal for them
ONE_SHOT = {"orders-migrate"}

# How long the system must stay normal before it counts. Services push metrics
# every 15 s and Prometheus checks the rules every 15 s, so a problem can take
# up to about 30 s to show up as a pending alert.
SETTLE_SECONDS = 30


def container_problems(expected: list[str], containers: list[dict]) -> list[str]:
    """What is wrong with the containers, given the services compose.yaml defines."""
    by_service = {container["Service"]: container for container in containers}
    problems = []
    for service in expected:
        container = by_service.get(service)
        if container is None:
            problems.append(f"{service}: no container")
        elif service in ONE_SHOT:
            if container["State"] == "exited" and container["ExitCode"] != 0:
                problems.append(f"{service}: exited with code {container['ExitCode']}")
        elif container["State"] != "running":
            problems.append(f"{service}: {container['State']}")
        elif container.get("Health") not in ("", "healthy"):
            problems.append(f"{service}: {container['Health']}")
    return problems


def alert_problems(alerts: list[dict]) -> list[str]:
    """One line per pending or firing alert, from the ALERTS series."""
    problems = []
    for alert in alerts:
        labels = alert["metric"]
        where = (
            labels.get("job")
            or labels.get("compose_service")
            or labels.get("instance", "")
        )
        problems.append(
            f"{labels['alertname']} {where}: {labels['alertstate']}".replace(" :", ":")
        )
    return sorted(problems)


def query(promql: str) -> list[dict]:
    """Run one instant query against Prometheus; returns its result list."""
    status, answer = api.call(
        "GET", f"{PROMETHEUS}/api/v1/query?" + urllib.parse.urlencode({"query": promql})
    )
    if status != 200:
        raise RuntimeError(f"Prometheus answered {status} to {promql!r}: {answer}")
    return answer["data"]["result"]


def compose_json(*args: str) -> list[dict]:
    out = subprocess.run(
        [*COMPOSE, *args, "--format", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    # Compose prints one JSON object per line
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def problems() -> list[str]:
    """Everything that is not normal right now; an empty list means normal."""
    # Only services without a profile: the load generator is not part of the system
    expected = subprocess.run(
        [*COMPOSE, "config", "--services"], capture_output=True, text=True, check=True
    ).stdout.split()
    found = container_problems(expected, compose_json("ps", "--all"))
    try:
        found += alert_problems(query("ALERTS"))
    except OSError as error:
        found.append(f"prometheus: cannot ask it about alerts ({error})")
    return found


def requests_per_second() -> float:
    """Requests reaching the gateway, per second, over the last minute."""
    result = query(
        'sum(rate(http_server_request_duration_seconds_count{job="gateway"}[1m]))'
    )
    return float(result[0]["value"][1]) if result else 0.0


def wait(timeout_seconds: float, poll_seconds: float = 5) -> bool:
    """Wait until the system has been normal for SETTLE_SECONDS. False if the time runs out first."""
    deadline = time.monotonic() + timeout_seconds
    normal_since, shown = None, None
    while time.monotonic() < deadline:
        found = problems()
        if found:
            normal_since = None
            if found != shown:
                print("  not yet: " + "; ".join(found), flush=True)
                shown = found
        else:
            if normal_since is None:
                print(
                    f"  normal; checking it stays so for {SETTLE_SECONDS} s", flush=True
                )
                normal_since, shown = time.monotonic(), None
            if time.monotonic() - normal_since >= SETTLE_SECONDS:
                return True
        time.sleep(poll_seconds)
    return False
