"""The service map against the real system: a number that changes there must
change here too."""

import re
from pathlib import Path

import yaml

from app.topology import TOPOLOGY

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((ROOT / "compose" / "compose.yaml").read_text())["services"]


def text(path: str) -> str:
    return (ROOT / path).read_text()


def setting(path: str, pattern: str) -> str:
    return re.search(pattern, text(path))[1]


def test_who_calls_whom():
    assert COMPOSE["gateway"]["environment"]["ORDERS_URL"] == "http://orders:8001"
    assert COMPOSE["orders"]["environment"]["PAYMENTS_URL"] == "http://payments:8080"
    assert COMPOSE["orders"]["environment"]["REDIS_URL"].startswith("redis://cache:")
    assert COMPOSE["orders"]["environment"]["DATABASE_URL"].endswith(
        "@postgres:5432/orders"
    )
    assert COMPOSE["payments"]["environment"]["DATABASE_URL"].endswith(
        "//postgres:5432/payments"
    )
    assert COMPOSE["payments"]["environment"]["BANK_URL"].startswith("http://bank-api:")
    for host in ["http://orders:8001", "http://payments:8080", '"cache"', '"bank-api"']:
        assert host in TOPOLOGY


def test_limits():
    assert (COMPOSE["orders"]["cpus"], COMPOSE["orders"]["mem_limit"]) == (1, "256m")
    assert COMPOSE["orders"]["memswap_limit"] == "256m"  # no swap
    assert (COMPOSE["payments"]["cpus"], COMPOSE["payments"]["mem_limit"]) == (
        1,
        "768m",
    )
    assert COMPOSE["postgres"]["cpus"] == 2
    assert "1 CPU, 256 MB of memory, no swap" in TOPOLOGY
    assert "1 CPU, 768 MB of memory" in TOPOLOGY
    assert "Limit: 2 CPUs" in TOPOLOGY


def test_the_jvm():
    dockerfile = text("services/payments/Dockerfile")
    for flag in ["MaxRAMPercentage=50", "+UseG1GC", "+ExitOnOutOfMemoryError"]:
        assert flag in dockerfile
    assert "up to 50%" in TOPOLOGY and "G1" in TOPOLOGY


def test_timeouts_and_pools():
    gateway, orders = "services/gateway/app/config.py", "services/orders/app/config.py"
    payments = "services/payments/src/main/resources/application.yaml"
    assert setting(gateway, r'DOWNSTREAM_TIMEOUT_SECONDS", "(\d+)"') == "5"
    assert setting(orders, r'PAYMENTS_TIMEOUT_SECONDS", "(\d+)"') == "4"
    assert setting(orders, r'CACHE_TIMEOUT_SECONDS", "(\d+)"') == "1"
    assert setting(orders, r'STATEMENT_TIMEOUT_MS", "(\d+)"') == "2000"
    assert setting("services/orders/app/db.py", r"pool_size=(\d+)") == "5"
    assert setting("services/orders/app/db.py", r"max_overflow=(\d+)") == "5"
    assert setting(payments, r"maximum-pool-size: (\d+)") == "10"
    assert setting(payments, r"connection-timeout: (\d+)") == "3000"
    assert setting(payments, r"connect-timeout-ms: (\d+)") == "1000"
    assert (
        setting(payments, r"read-timeout-ms: \$\{BANK_READ_TIMEOUT_MS:(\d+)\}")
        == "3000"
    )
    # Compose doesn't override any of them
    for service in ["gateway", "orders", "payments"]:
        environment = COMPOSE[service].get("environment", {})
        assert not any("TIMEOUT" in key for key in environment), service
    for phrase in [
        "gives up after 5 s",
        "gives up after 4 s",
        "gives up after 1 s",
        "at most 2 s",
        "pool of 5 connections\n    plus 5 extra",
        "pool of 10",
        "at most 3 s for one",
        "1 s to connect, 3 s to answer",
    ]:
        assert phrase in TOPOLOGY, phrase


def test_docker_restarts_every_component():
    for service in ["gateway", "orders", "payments", "postgres", "redis"]:
        assert COMPOSE[service]["restart"] == "unless-stopped"
