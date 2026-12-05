"""Tests for the internal settings API: the token check, and what may be changed."""

import pytest
from fastapi.testclient import TestClient

from app import config, internal
from app.main import app

TOKEN = {"X-Internal-Token": "test-token"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "INTERNAL_TOKEN", "test-token")
    # Example settings; the real ones belong to the code that reads them
    monkeypatch.setattr(
        internal, "DEFAULTS", {"slow_mode": False, "batch_size": 10, "ratio": 0.5}
    )
    monkeypatch.setattr(internal, "current", dict(internal.DEFAULTS))
    return TestClient(app)


def test_reading_needs_the_token(client):
    assert client.get("/internal/settings").status_code == 403
    assert (
        client.get(
            "/internal/settings", headers={"X-Internal-Token": "wrong"}
        ).status_code
        == 403
    )
    assert client.get("/internal/settings", headers=TOKEN).json() == {
        "slow_mode": False,
        "batch_size": 10,
        "ratio": 0.5,
    }


def test_with_no_token_configured_everything_is_refused(client, monkeypatch):
    monkeypatch.setattr(config, "INTERNAL_TOKEN", "")
    assert (
        client.get("/internal/settings", headers={"X-Internal-Token": ""}).status_code
        == 403
    )


def test_a_change_applies_and_a_reset_restores_the_defaults(client):
    changed = client.patch(
        "/internal/settings", headers=TOKEN, json={"slow_mode": True, "ratio": 2}
    )
    assert changed.status_code == 200
    assert changed.json() == {"slow_mode": True, "batch_size": 10, "ratio": 2.0}
    assert internal.current["slow_mode"] is True

    assert (
        client.delete("/internal/settings", headers=TOKEN).json() == internal.DEFAULTS
    )
    assert internal.current == internal.DEFAULTS


@pytest.mark.parametrize(
    "change",
    [
        {"no_such_setting": 1},
        {"slow_mode": 1},  # a number where a true/false is expected
        {"batch_size": True},  # a true/false where a number is expected
        {"batch_size": "10"},
        {"slow_mode": True, "batch_size": 2.5},  # one bad value: nothing changes
    ],
)
def test_unknown_settings_and_wrong_types_are_refused_whole(client, change):
    assert (
        client.patch("/internal/settings", headers=TOKEN, json=change).status_code
        == 400
    )
    assert internal.current == internal.DEFAULTS
