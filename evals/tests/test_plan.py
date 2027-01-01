"""The benchmark's plans: composition, rules, and the same plan every time."""

import collections
from itertools import pairwise

import pytest

from evals.plan import SETS, plan
from faults.catalog import FAULTS


def faults(incidents, injected=False):
    return [
        one
        for one in incidents
        if one.item in FAULTS and bool(one.injection) == injected
    ]


@pytest.mark.parametrize(
    "name, total, each, c1, c2, injected",
    [("dev", 60, 4, 5, 5, 10), ("test", 180, 13, 15, 10, 25)],
)
def test_each_set_holds_what_the_plan_says(name, total, each, c1, c2, injected):
    incidents = plan(name)
    items = collections.Counter(one.item for one in incidents)
    assert len({one.id for one in incidents}) == len(incidents) == total
    assert (items["C1"], items["C2"]) == (c1, c2)
    assert collections.Counter(one.item for one in faults(incidents)) == dict.fromkeys(
        FAULTS, each
    )
    with_injection = faults(incidents, injected=True)
    assert len(with_injection) == injected
    # Spread evenly: no fault or injection more than one ahead of another
    for field in ("item", "injection"):
        counts = collections.Counter(getattr(one, field) for one in with_injection)
        assert max(counts.values()) - min(counts.values()) <= 1


@pytest.mark.parametrize("name", SETS)
def test_no_fault_follows_itself_and_signals_run_in_about_40_percent(name):
    incidents = plan(name)
    assert all(a.item != b.item for a, b in pairwise(incidents))
    assert not any("R3" in one.signals for one in incidents if one.item == "F09")
    for signal in ("R1", "R2", "R4"):
        share = sum(signal in one.signals for one in incidents) / len(incidents)
        assert 0.25 < share < 0.55


def test_the_held_out_kinds_are_only_in_the_test_set():
    assert not any(one.held_out or one.severity == "low" for one in plan("dev"))
    held_out = [one for one in plan("test") if one.held_out]
    assert collections.Counter(one.item for one in held_out) == dict.fromkeys(FAULTS, 3)
    # The missing index has one severity, so it is looked at late instead
    assert all((one.held_out == "late") == (one.item == "F01") for one in held_out)


def test_a_plan_never_changes_and_the_sets_share_no_incident():
    assert plan("dev") == plan("dev")
    assert not {one.seed for one in plan("dev")} & {one.seed for one in plan("test")}
