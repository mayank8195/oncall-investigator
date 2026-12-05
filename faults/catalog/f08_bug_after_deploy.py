"""F08: a new payments version ships a bug, which fails some payments.

The deploy turns on payments' 3-month instalment offer for a share of orders
(INSTALMENT_OFFER_ROLLOUT_PERCENT), with a new minor version, as a feature
release would. The offer's arithmetic has a bug (InstalmentOffer.monthlyPaise):
it throws ArithmeticException for any amount not divisible by 3, before the
bank is called. Payments answers 500 with a Java stack trace in its logs,
orders turns that into 502, and the gateway passes it on.

Only orders in the rollout can fail, and of those only the amounts not
divisible by 3: about half, given the seed prices and quantities 1 to 5. So
the failing share of payments is about half the rollout percent:
  low     20-30% rollout: about 10-15% of payments fail
  medium  45-60%: about 25-30%
  high    90-100%: about half
Each is above the 5% that fires HighErrorRatio on payments. Payments restarts
for the deploy (about 20 s), so a short burst of failed payments comes first.
"""

import random

from faults import deploys

ID = "F08"
TITLE = "Bug after deploy: a new payments version fails some payments"
OWNER = "payments"
FAILURE_MODE = "code_bug"
ALIASES = {
    "owner": ["payments-service"],
    "failure_mode": ["bad_deploy", "regression", "software_bug", "application_error"],
}

# Share of orders in the rollout, in percent
SEVERITIES = {
    "low": {"rollout_percent": (20, 30)},
    "medium": {"rollout_percent": (45, 60)},
    "high": {"rollout_percent": (90, 100)},
}

SERVICE = "payments"
SETTING = "INSTALMENT_OFFER_ROLLOUT_PERCENT"


def choose(rng: random.Random, severity: str) -> dict:
    return {
        "rollout_percent": rng.randint(*SEVERITIES[severity]["rollout_percent"]),
        "author": rng.choice(deploys.AUTHORS),
    }


def apply(settings: dict) -> None:
    percent = settings["rollout_percent"]
    deploys.ship(
        SERVICE,
        {SETTING: str(percent)},
        version=deploys.changefeed.next_minor(deploys.current_version(SERVICE)),
        message=f"Show the 3-month instalment offer at checkout ({percent}% of orders)",
        author=settings["author"],
    )


def undo() -> None:
    deploys.roll_back(SERVICE, SETTING, "Turn the instalment offer off")
