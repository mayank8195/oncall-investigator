"""Deploys made and undone by faults, with Docker replaced by fakes.

Covers changefeed/deploy.py's rollback of a failed deploy (D52) and --unset,
and the on/off test that faults/deploys.py relies on.
"""

import json
import random

import pytest

from changefeed import deploy as changefeed
from faults import deploys
from faults.catalog import FAULTS


@pytest.fixture
def system(tmp_path, monkeypatch):
    """Deploy files in a temporary folder; 'recreate' succeeds unless told to fail."""
    monkeypatch.setattr(changefeed, "DEPLOYS", tmp_path / "deploys")
    monkeypatch.setattr(changefeed, "CHANGES", tmp_path / "changes.jsonl")
    state = {"fail_with": None, "recreated": []}

    def recreate(service):
        state["recreated"].append(
            changefeed.read_env(changefeed.DEPLOYS / f"{service}.env")
        )
        problem, state["fail_with"] = state["fail_with"], None
        return problem

    monkeypatch.setattr(changefeed, "recreate", recreate)
    # The container has exactly what the env file says
    monkeypatch.setattr(
        changefeed,
        "container_env",
        lambda service: changefeed.read_env(changefeed.DEPLOYS / f"{service}.env"),
    )
    return state


def records():
    return [json.loads(line) for line in changefeed.CHANGES.read_text().splitlines()]


def test_failed_deploy_puts_the_previous_settings_back(system):
    changefeed.deploy("gateway", {"A": "1"})
    system["fail_with"] = "gateway is unhealthy"

    record = changefeed.deploy("gateway", {"A": "2"})

    assert record["result"] == "failed"
    assert record["rolled_back"] is True
    assert changefeed.read_env(changefeed.DEPLOYS / "gateway.env")["A"] == "1"
    # Recreated with the bad settings, then again with the old ones
    assert [r["A"] for r in system["recreated"][-2:]] == ["2", "1"]


def test_failed_first_deploy_leaves_no_settings_file(system):
    system["fail_with"] = "gateway is unhealthy"

    changefeed.deploy("gateway", {"A": "1"})

    assert not (changefeed.DEPLOYS / "gateway.env").exists()


def test_unset_drops_only_that_setting(system):
    changefeed.deploy("gateway", {"A": "1", "B": "2"})

    record = changefeed.deploy("gateway", {}, unset=["A"])

    settings = changefeed.read_env(changefeed.DEPLOYS / "gateway.env")
    assert "A" not in settings and settings["B"] == "2"
    assert record["changes"] == {"A": {"from": "1", "to": None}}


def test_versions():
    assert changefeed.next_patch("1.0.3") == "1.0.4"
    assert changefeed.next_minor("1.0.3") == "1.1.0"


@pytest.mark.parametrize("fault_id", ["F05", "F08"])
def test_deploy_faults_turn_on_and_off_through_deploys(system, fault_id):
    fault = FAULTS[fault_id]
    fault.undo()  # off already: nothing deployed
    assert not changefeed.CHANGES.exists()

    fault.apply(fault.choose(random.Random(1), "medium"))
    assert deploys.is_on(fault.SERVICE, fault.SETTING)

    fault.undo()
    fault.undo()  # safe to repeat
    assert not deploys.is_on(fault.SERVICE, fault.SETTING)
    # The fault's deploy, then one rollback deploy; both look like any other
    assert [r["result"] for r in records()] == ["succeeded", "succeeded"]
    assert records()[0]["author"] in deploys.AUTHORS


def test_bug_release_is_a_new_minor_version(system):
    fault = FAULTS["F08"]
    fault.apply(fault.choose(random.Random(1), "low"))
    assert records()[0]["version"] == "1.1.0"


def test_failed_fault_deploy_raises(system):
    fault = FAULTS["F05"]
    system["fail_with"] = "gateway is unhealthy"
    with pytest.raises(RuntimeError, match="failed"):
        fault.apply(fault.choose(random.Random(1), "high"))
    assert not deploys.is_on(fault.SERVICE, fault.SETTING)
