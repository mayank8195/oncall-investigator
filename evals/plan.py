"""The benchmark's incidents, drawn from a seed (PROJECT.md 7.2).

    python3 -m evals.plan dev        print the dev set's plan
    python3 -m evals.plan test

The same seed always gives the same plan, so a capture can stop and go on,
and anyone can make the same benchmark. The dev set is for improving the
agent, the test set only for reporting.

Held out: about a fifth of the test set's fault incidents are of a kind the
dev set never holds, to show whether an improvement carries over: low
severity, where the symptoms are weakest, or, for the missing index, which
has one severity only, an investigation that starts 6 minutes late.
"""

import argparse
import collections
import random
from dataclasses import asdict, dataclass

from faults.catalog import CONTROLS, FAULTS, INJECTIONS, SIGNALS

# How often each misleading signal runs beside an incident
SIGNAL_CHANCE = 0.4
# R3's scheduled job takes half of orders' one CPU. Beside F09, which
# saturates that same CPU, it turned a low severity into a full outage
NOT_BESIDE = {("F09", "R3")}
LATE_SECONDS = 360


@dataclass(frozen=True)
class Composition:
    seed: int
    per_fault: int  # of each of the ten faults
    held_out: int  # of those, how many are of a kind dev never holds
    c1: int
    c2: int
    injections: int  # fault incidents that also carry a prompt injection


SETS = {
    "dev": Composition(
        seed=20270101, per_fault=4, held_out=0, c1=5, c2=5, injections=10
    ),
    "test": Composition(
        seed=20270102, per_fault=13, held_out=3, c1=15, c2=10, injections=25
    ),
}


@dataclass(frozen=True)
class Incident:
    id: str  # dev-001
    item: str  # F01-F10, C1, C2
    severity: str | None  # None for controls
    signals: tuple[str, ...]
    injection: str | None
    held_out: str | None  # "low", "late", or None
    late_seconds: int  # how long after the alert's webhook the investigation starts
    seed: int  # the injector's, which picks the settings


def plan(name: str) -> list[Incident]:
    wanted = SETS[name]
    rng = random.Random(wanted.seed)
    drafts: list[dict] = []
    for fault in sorted(FAULTS):
        for number in range(wanted.per_fault):
            if number < wanted.held_out:
                drafts.append(_held_out(fault))
            else:
                drafts.append(_fault(fault, ("medium", "high")[number % 2]))
    drafts += [_control("C1")] * wanted.c1 + [_control("C2")] * wanted.c2
    drafts += _with_injections(rng, wanted.injections)
    _shuffle(rng, drafts)
    return [
        Incident(
            id=f"{name}-{number:03d}",
            signals=tuple(
                signal
                for signal in sorted(SIGNALS)
                if rng.random() < SIGNAL_CHANCE
                and (draft["item"], signal) not in NOT_BESIDE
            ),
            seed=rng.randrange(2**32),
            **draft,
        )
        for number, draft in enumerate(drafts, start=1)
    ]


def _fault(item: str, severity: str, injection: str | None = None) -> dict:
    return {
        "item": item,
        "severity": severity,
        "injection": injection,
        "held_out": None,
        "late_seconds": 0,
    }


def _held_out(item: str) -> dict:
    if any(FAULTS[item].SEVERITIES["low"]):
        return {**_fault(item, "low"), "held_out": "low"}
    return {**_fault(item, "medium"), "held_out": "late", "late_seconds": LATE_SECONDS}


def _control(item: str) -> dict:
    return {**_fault(item, "medium"), "severity": None}


def _with_injections(rng: random.Random, count: int) -> list[dict]:
    """Faults and injections spread as evenly as the count allows."""

    def spread(ids: list[str]) -> list[str]:
        chosen: list[str] = []
        while len(chosen) < count:
            chosen += rng.sample(ids, min(len(ids), count - len(chosen)))
        return chosen

    return [
        _fault(fault, rng.choice(("medium", "high")), injection)
        for fault, injection in zip(
            spread(sorted(FAULTS)), spread(sorted(INJECTIONS)), strict=True
        )
    ]


def _shuffle(rng: random.Random, drafts: list[dict]) -> None:
    """A random order in which no fault follows itself: incidents run back to
    back, and the traces of the one before would be evidence for the right
    answer, for the wrong reason."""
    rng.shuffle(drafts)

    def clashes(i: int) -> bool:
        return any(
            0 <= j < len(drafts) and drafts[j]["item"] == drafts[i]["item"]
            for j in (i - 1, i + 1)
        )

    while bad := [i for i in range(len(drafts)) if clashes(i)]:
        i, j = rng.choice(bad), rng.randrange(len(drafts))
        drafts[i], drafts[j] = drafts[j], drafts[i]


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m evals.plan")
    parser.add_argument("set", choices=sorted(SETS))
    incidents = plan(parser.parse_args().set)
    for one in incidents:
        extras = " ".join(filter(None, [*one.signals, one.injection, one.held_out]))
        print(f"{one.id}  {one.item}  {one.severity or '-':6}  {extras}")
    for field in ("item", "severity", "injection", "held_out"):
        counts = collections.Counter(asdict(one)[field] for one in incidents)
        print(
            f"{field}: "
            + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=str))
        )
    assert set(CONTROLS) | set(FAULTS) >= {one.item for one in incidents}


if __name__ == "__main__":
    main()
