"""Faults that work through a service's runtime settings (F02, F03, F09): putting
them back after a restart, and turning them off when the service can't answer.
Docker is replaced by fakes."""

import pytest

from faults import __main__ as cli
from faults import internal
from faults.catalog import FAULTS


@pytest.fixture
def orders(monkeypatch):
    """A fake orders: its live settings, whether it runs, and what was done to it.
    It answers for any service, so it stands in for payments too (F02)."""
    state = {"settings": {"response_sample_rate": 0.0, "ranking_iterations": 0}}
    state.update(running=True, stuck=False, changes=[], restarts=0)

    def change(service, values):
        if state["stuck"]:
            raise RuntimeError("orders settings PATCH failed: timed out")
        state["changes"].append(values)
        state["settings"].update(values)
        return state["settings"]

    def restart(service):
        state["restarts"] += 1
        state["stuck"] = False
        state["settings"] = {"response_sample_rate": 0.0, "ranking_iterations": 0}

    monkeypatch.setattr(internal, "change", change)
    monkeypatch.setattr(internal, "read", lambda service: dict(state["settings"]))
    monkeypatch.setattr(internal, "running", lambda service: state["running"])
    monkeypatch.setattr(internal, "restart", restart)
    monkeypatch.setattr(internal, "WAIT_SECONDS", 0)
    return state


def test_keep_puts_a_setting_back_after_a_restart_only(orders):
    fault = FAULTS["F09"]
    fault.apply({"iterations": 11000})
    fault.keep({"iterations": 11000})
    assert len(orders["changes"]) == 1  # still on: nothing to do

    orders["settings"]["ranking_iterations"] = 0  # orders restarted
    fault.keep({"iterations": 11000})
    assert orders["settings"]["ranking_iterations"] == 11000


def test_putting_back_a_stopped_service_is_already_done(orders):
    orders["running"] = False
    FAULTS["F09"].undo()
    assert orders["changes"] == [] and orders["restarts"] == 0


def test_a_service_too_busy_to_answer_is_restarted(orders):
    FAULTS["F09"].apply({"iterations": 15000})
    orders["stuck"] = True  # its own load blocks the settings API
    FAULTS["F09"].undo()
    assert orders["restarts"] == 1
    assert orders["settings"]["ranking_iterations"] == 0


def test_a_service_still_starting_gets_more_tries_not_a_restart(orders, monkeypatch):
    failures = iter([RuntimeError("connection refused")])
    real_change = internal.change

    def flaky_change(service, values):
        for error in failures:
            raise error
        return real_change(service, values)

    monkeypatch.setattr(internal, "change", flaky_change)
    FAULTS["F09"].undo()
    assert orders["restarts"] == 0


@pytest.mark.parametrize(
    "fault_id, settings, setting, live",
    [
        ("F03", {"sample_percent": 85}, "response_sample_rate", 0.85),
        ("F02", {"percent": 8}, "quick_charge_check_percent", 8),
    ],
)
def test_a_leak_is_undone_by_a_restart_and_only_when_on(
    orders, fault_id, settings, setting, live
):
    fault = FAULTS[fault_id]
    fault.undo()
    assert orders["restarts"] == 0  # off: nothing to free

    fault.apply(settings)
    assert orders["settings"][setting] == live
    fault.undo()
    fault.undo()
    assert orders["restarts"] == 1


def test_hold_calls_keep_on_everything_running(monkeypatch):
    calls = []

    class Fault:
        @staticmethod
        def keep(settings):
            calls.append(settings)
            if len(calls) == 1:
                raise RuntimeError("restarting")  # ignored: tried again next time

    class Signal:  # no keep(): skipped
        pass

    monkeypatch.setattr(cli, "KEEP_SECONDS", 0.01)
    cli.hold([(Signal, {}), (Fault, {"x": 1})], seconds=0.05)
    assert len(calls) >= 3
