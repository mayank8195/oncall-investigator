"""Every fault definition is complete, and picks its settings repeatably and within range."""

import random

import pytest

from faults.catalog import FAULTS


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
