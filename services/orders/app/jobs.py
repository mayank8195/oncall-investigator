"""Scheduled jobs: orders rebuilds its product search index every few minutes.

The runtime setting search_index_interval_seconds is the time between runs (0
by default: never). When it is turned on, the first run starts at once. Each
run is a child process (app/search_index.py), not a thread: one Python process
runs one thread of Python at a time, so a job in a thread would hold up every
request while it computes. The child gets no OpenTelemetry settings, so it
sends nothing of its own; it shows only as the container's CPU, and as the
start and finish lines logged here.

Harmless at the steady load, on purpose, for misleading signal R3: a CPU spike
that comes and goes on a schedule, whatever else is happening.
"""

import logging
import os
import subprocess
import sys
import threading
import time

from app import internal

logger = logging.getLogger("orders.jobs")

# How often the scheduler looks at the setting, in seconds
TICK_SECONDS = 1


def _child_environment() -> dict[str, str]:
    # Without opentelemetry-instrument's PYTHONPATH and the OTEL_* settings,
    # the child would start exporting telemetry as a second orders
    keep = {"PATH", "HOME", "LANG"}
    environment = {name: value for name, value in os.environ.items() if name in keep}
    environment["OTEL_SDK_DISABLED"] = "true"
    return environment


def run_search_index() -> None:
    """Run one rebuild and wait for it. Stops it early if the job is switched off."""
    logger.info("scheduled job started: search index rebuild")
    started = time.monotonic()
    child = subprocess.Popen(
        [sys.executable, "-m", "app.search_index"], env=_child_environment()
    )
    while child.poll() is None:
        if not internal.current.get("search_index_interval_seconds", 0):
            child.terminate()
            child.wait()
            logger.info("scheduled job stopped: search index rebuild")
            return
        time.sleep(TICK_SECONDS)
    seconds = time.monotonic() - started
    if child.returncode == 0:
        logger.info("scheduled job finished: search index rebuild in %.1f s", seconds)
    else:
        logger.warning(
            "scheduled job failed: search index rebuild, exit code %s",
            child.returncode,
        )


def _schedule() -> None:
    last_run = None
    while True:
        interval = internal.current.get("search_index_interval_seconds", 0)
        if not interval:
            last_run = None
        elif last_run is None or time.monotonic() - last_run >= interval:
            last_run = time.monotonic()
            try:
                run_search_index()
            except OSError:
                logger.exception("scheduled job could not start: search index rebuild")
        time.sleep(TICK_SECONDS)


def start() -> None:
    """Start the scheduler in the background; it lives as long as the process."""
    threading.Thread(target=_schedule, name="scheduler", daemon=True).start()
