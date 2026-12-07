"""R1: orders logs a harmless deprecation warning, sometimes far more than usual.

Turns up orders' runtime setting legacy_path_rate, the share of product lists
that call Python's deprecated datetime.utcnow() (app/legacy.py). Each call logs
Python's own warning:

  DeprecationWarning: datetime.datetime.utcnow() is deprecated and scheduled
  for removal in a future version. ...

Usually a trickle (5-15% of product lists, about one line every 1-3 s at the
steady load); in about one incident in three, every product list (about six
lines a second). Either way it is the loudest thing in orders' logs, at level
WARNING, and means nothing for the incident. Tests mistaking volume for
importance.
"""

import random

from faults import internal

ID = "R1"
TITLE = "Noisy deprecation warning in orders' logs"

SERVICE = "orders"
SETTING = "legacy_path_rate"
USUAL_RATE = (0.05, 0.15)
LOUD_CHANCE = 1 / 3


def choose(rng: random.Random, incident) -> dict:
    if rng.random() < LOUD_CHANCE:
        return {"rate": 1.0}
    return {"rate": round(rng.uniform(*USUAL_RATE), 2)}


def apply(settings: dict) -> None:
    internal.change(SERVICE, {SETTING: settings["rate"]})


def keep(settings: dict) -> None:
    internal.ensure(SERVICE, {SETTING: settings["rate"]})


def undo() -> None:
    internal.put_back(SERVICE, {SETTING: 0.0})
