"""R2: a healthy deploy of another service, 3-10 minutes before the fault.

An ordinary deploy through changefeed/deploy.py: a new patch version, a usual
message, an author from the same people who ship the faulty deploys (F05,
F08), and a restart of the service. Nothing in it is wrong. It is the most
recent change before the trouble, which is what tempts blaming it; its timing
(minutes before the symptoms start) and its contents are what clear it.

The service is gateway, orders or payments, never the one the fault lives in,
so the deploy is always unrelated; never mock-bank, which stands in for an
outside bank whose deploys we would not see. It changes no setting, only the
version, so the service runs as before. Measured: the restart is the only
trace; payments' (11 s, the JVM starting) failed about 1% of orders' requests
for a minute, gateway's and orders' showed nothing; no alert fired.

A healthy deploy stays: undo does nothing, as no team rolls back a good
release. 3-10 minutes is the gap agreed for piece 7 (the plan said 5-20; R2
runs in about 40% of incidents, and each minute of gap is capture time).
"""

import random

from faults import deploys

ID = "R2"
TITLE = "Healthy deploy of an unrelated service shortly before the fault"

LEAD_SECONDS = (180, 600)
MESSAGES = {
    "gateway": (
        "Upgrade FastAPI and Starlette to the latest patch releases",
        "Bump base image for OS security patches",
        "Add the request ID to more log lines",
    ),
    "orders": (
        "Upgrade SQLAlchemy and psycopg to the latest patch releases",
        "Bump base image for OS security patches",
        "Tidy up order schema validation messages",
    ),
    "payments": (
        "Upgrade Spring Boot to the latest patch release",
        "Bump base image for OS security patches",
        "Clearer log message when the bank declines a card",
    ),
}


def choose(rng: random.Random, incident) -> dict:
    owner = getattr(incident, "OWNER", None)
    service = rng.choice([name for name in sorted(MESSAGES) if name != owner])
    return {
        "service": service,
        "message": rng.choice(MESSAGES[service]),
        "author": rng.choice(deploys.AUTHORS),
        "lead_seconds": rng.randint(*LEAD_SECONDS),
    }


def apply(settings: dict) -> None:
    service = settings["service"]
    deploys.ship(
        service,
        {},
        version=deploys.changefeed.next_patch(deploys.current_version(service)),
        message=settings["message"],
        author=settings["author"],
    )


def undo() -> None:
    pass
