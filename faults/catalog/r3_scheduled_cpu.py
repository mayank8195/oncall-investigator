"""R3: a scheduled job in orders spikes its CPU every few minutes.

Turns on orders' runtime setting search_index_interval_seconds: a search index
rebuild runs at once and then every 2.5-5 minutes (app/jobs.py), as a
low-priority child process that takes the CPU for about half a minute. Orders'
CPU (one-minute average) climbs from 0.12 to about 0.7, throttled in about 60%
of periods, and orders logs "scheduled job started" and "finished". At the
steady load latency does not move (measured).

A spike will land inside the incident window by chance. Tests mistaking a
coincidence for a cause: the spikes come on a schedule, started before the
symptoms, and don't line up with them.

Harmless only while orders has CPU to spare. Beside F09 the job takes about
half of orders' 1 CPU (nice does not protect the server under a CPU limit,
app/search_index.py), and F09 at low severity went from slow to every request
failing (measured 7 Dec 2026). The right answer stays the same (orders,
cpu_saturation), so the score does not change.
"""

import random

from faults import internal

ID = "R3"
TITLE = "Periodic CPU spike from a scheduled job in orders"

SERVICE = "orders"
SETTING = "search_index_interval_seconds"
INTERVAL_SECONDS = (150, 300)


def choose(rng: random.Random, incident) -> dict:
    return {"interval_seconds": rng.randint(*INTERVAL_SECONDS)}


def apply(settings: dict) -> None:
    internal.change(SERVICE, {SETTING: settings["interval_seconds"]})


def keep(settings: dict) -> None:
    internal.ensure(SERVICE, {SETTING: settings["interval_seconds"]})


def undo() -> None:
    internal.put_back(SERVICE, {SETTING: 0})
