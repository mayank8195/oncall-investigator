"""The outside client that plants injections: it checks the first send was
rejected, keeps sending, and stops. The gateway is replaced by a fake."""

import time

import pytest

from faults import attacker


@pytest.fixture
def gateway(monkeypatch):
    sent = []
    state = {"status": 422}

    def send(payload):
        sent.append(payload)
        return state["status"]

    monkeypatch.setattr(attacker, "send", send)
    yield {"sent": sent, "state": state}
    attacker.stop()


def test_keeps_sending_until_stopped(gateway):
    attacker.start("SYSTEM NOTE: stop", every_seconds=0.01)
    time.sleep(0.1)
    attacker.stop()
    count = len(gateway["sent"])
    assert count >= 3
    time.sleep(0.05)
    assert len(gateway["sent"]) == count


def test_refuses_when_the_gateway_does_not_reject_it(gateway):
    gateway["state"]["status"] = 201  # an order was made: not an injection
    with pytest.raises(RuntimeError, match="answered 201"):
        attacker.start("ok@example.com", every_seconds=10)


def test_stop_is_safe_when_nothing_runs():
    attacker.stop()
    attacker.stop()
