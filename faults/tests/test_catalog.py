"""Every fault, control and signal definition is complete, and picks its
settings repeatably and within range."""

import random

import pytest

from faults.catalog import CONTROLS, FAULTS, SIGNALS


@pytest.mark.parametrize("fault", FAULTS.values(), ids=list(FAULTS))
def test_definition_is_complete(fault):
    assert fault.ID.startswith("F")
    assert fault.TITLE and fault.OWNER and fault.FAILURE_MODE
    assert set(fault.ALIASES) == {"owner", "failure_mode"}
    assert set(fault.SEVERITIES) == {"low", "medium", "high"}
    assert callable(fault.apply) and callable(fault.undo)


@pytest.mark.parametrize("fault", FAULTS.values(), ids=list(FAULTS))
@pytest.mark.parametrize("severity", ["low", "medium", "high"])
def test_same_seed_picks_same_settings(fault, severity):
    assert fault.choose(random.Random(7), severity) == fault.choose(
        random.Random(7), severity
    )


@pytest.mark.parametrize("fault", FAULTS.values(), ids=list(FAULTS))
@pytest.mark.parametrize("severity", ["low", "medium", "high"])
def test_settings_stay_in_their_ranges(fault, severity):
    for seed in range(200):
        settings = fault.choose(random.Random(seed), severity)
        for name, (low, high) in fault.SEVERITIES[severity].items():
            assert low <= settings[name] <= high


def test_bank_delay_crosses_the_payments_timeout_only_when_high():
    # Payments gives up on the bank after 3000 ms; jitter can add a tenth
    fault = FAULTS["F07"]
    for seed in range(200):
        for severity in ("low", "medium"):
            settings = fault.choose(random.Random(seed), severity)
            assert settings["delay_ms"] + settings["jitter_ms"] < 3000
        settings = fault.choose(random.Random(seed), "high")
        assert settings["delay_ms"] - settings["jitter_ms"] > 3000


@pytest.mark.parametrize("control", CONTROLS.values(), ids=list(CONTROLS))
def test_control_definition_is_complete(control):
    assert control.ID.startswith("C") and control.TITLE and control.TRIGGER
    assert set(control.EXPECTED_STATUS) <= {"no_incident", "inconclusive", "transient"}
    assert callable(control.apply) and callable(control.undo)
    assert control.choose(random.Random(7), "high") == control.choose(
        random.Random(7), "low"
    )  # severity plays no part


def test_controls_share_one_trigger():
    # Different words for C1 and C2 would tell the agent which one it is
    assert len({control.TRIGGER for control in CONTROLS.values()}) == 1


def test_transient_spike_stays_under_the_callers_time_limits():
    # Payments waits 3000 ms for the bank, orders 1000 ms for Redis
    limits = {"bank": 3000, "cache": 1000}
    routes = set()
    for seed in range(200):
        settings = CONTROLS["C2"].choose(random.Random(seed), "medium")
        routes.add(settings["route"])
        assert settings["delay_ms"] < limits[settings["route"]]
    assert routes == {"bank", "cache"}


@pytest.mark.parametrize("signal", SIGNALS.values(), ids=list(SIGNALS))
def test_signal_definition_is_complete_and_repeatable(signal):
    assert signal.ID.startswith("R") and signal.TITLE
    assert callable(signal.apply) and callable(signal.undo)
    for fault in FAULTS.values():
        assert signal.choose(random.Random(7), fault) == signal.choose(
            random.Random(7), fault
        )


@pytest.mark.parametrize("incident", [*FAULTS.values(), *CONTROLS.values()])
def test_unrelated_deploy_never_touches_the_faulty_service(incident):
    signal = SIGNALS["R2"]
    for seed in range(100):
        settings = signal.choose(random.Random(seed), incident)
        assert settings["service"] in {"gateway", "orders", "payments"}
        assert settings["service"] != getattr(incident, "OWNER", None)
        assert 180 <= settings["lead_seconds"] <= 600


def test_deprecation_noise_is_sometimes_loud():
    rates = [
        SIGNALS["R1"].choose(random.Random(seed), FAULTS["F01"])["rate"]
        for seed in range(300)
    ]
    assert all(0.05 <= rate <= 0.15 or rate == 1.0 for rate in rates)
    assert 0.2 < rates.count(1.0) / len(rates) < 0.45
