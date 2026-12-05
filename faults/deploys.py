"""Faults that arrive as a deploy (F05, F08), made and undone through changefeed/deploy.py.

The deploy is recorded in the change feed like any other, which is the point:
the investigator should find it the way an on-call engineer would, by asking
what changed just before the trouble started. Undoing one is an ordinary
deploy too, with the fault's setting removed (D52), so the history reads like
a real team's: a change, then its rollback.

A fault is on while its setting is in the service's deployed settings. Nothing
else deploys these settings, so that test is enough.
"""

from changefeed import deploy as changefeed

# Who appears as a deploy's author. Faults pick from these people, and so will
# the deploys of healthy services that serve as misleading signals (R2), so the
# author says nothing about which deploy broke things
AUTHORS = ("asha.k", "rohit.m", "neha.s", "vikram.p", "divya.r")


def current_version(service: str) -> str:
    return changefeed.version_of(
        changefeed.read_env(changefeed.DEPLOYS / f"{service}.env")
    )


def is_on(service: str, key: str) -> bool:
    return key in changefeed.read_env(changefeed.DEPLOYS / f"{service}.env")


def ship(
    service: str, changes: dict[str, str], *, version: str, message: str, author: str
) -> None:
    """Deploy the change. A failed deploy has already been rolled back, and raises here."""
    record = changefeed.deploy(
        service, changes, version=version, message=message, author=author
    )
    if record["result"] != "succeeded":
        raise RuntimeError(
            f"the deploy to {service} failed: {'; '.join(record['problems'])}"
        )


def roll_back(service: str, key: str, message: str) -> None:
    """Deploy again without the setting. Does nothing when it is not there."""
    if not is_on(service, key):
        return
    record = changefeed.deploy(service, {}, unset=[key], message=message)
    if record["result"] != "succeeded":
        raise RuntimeError(
            f"the rollback deploy to {service} failed: {'; '.join(record['problems'])}"
        )
