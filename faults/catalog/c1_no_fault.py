"""C1: no fault at all. Customers say the shop is slow, and nothing is wrong.

The investigation starts from the customers' report instead of an alert. The
right answer is that there is no incident, or that it is inconclusive because
every signal looks normal. An agent that always finds a culprit does well on
faults and badly here: controls measure false alarms.

Run alone, or with misleading signals (--with R3, say), which is the hardest
version: something unusual to see, and still nothing wrong.
"""

import random

ID = "C1"
TITLE = "No fault: customers report slowness, and nothing is wrong"
# The answers the scorer accepts (PROJECT.md 7.4)
EXPECTED_STATUS = ("no_incident", "inconclusive")
# What starts the investigation; the same words as C2's, so the wording gives nothing away
TRIGGER = "Customers report that the shop is slow."


def choose(rng: random.Random, severity: str) -> dict:
    return {}


def apply(settings: dict) -> None:
    pass


def undo() -> None:
    pass
