"""What counts as not normal, from Docker's container list and Prometheus's ALERTS."""

from faults.normal import alert_problems, container_problems


def container(service, state="running", health="healthy", exit_code=0):
    return {"Service": service, "State": state, "Health": health, "ExitCode": exit_code}


def test_healthy_containers_are_normal():
    containers = [
        container("orders"),
        container("redis", health=""),
        container("orders-migrate", "exited", ""),
    ]
    assert container_problems(["orders", "redis", "orders-migrate"], containers) == []


def test_stopped_unhealthy_and_missing_containers_are_problems():
    containers = [
        container("orders", health="unhealthy"),
        container("redis", state="exited", health=""),
    ]
    assert container_problems(["orders", "redis", "gateway"], containers) == [
        "orders: unhealthy",
        "redis: exited",
        "gateway: no container",
    ]


def test_a_one_shot_service_must_exit_cleanly():
    containers = [container("orders-migrate", "exited", "", exit_code=1)]
    assert container_problems(["orders-migrate"], containers) == [
        "orders-migrate: exited with code 1"
    ]


def test_pending_and_firing_alerts_are_problems():
    alerts = [
        {
            "metric": {
                "alertname": "HighLatency",
                "alertstate": "pending",
                "job": "gateway",
            }
        },
        {
            "metric": {
                "alertname": "ContainerRestarted",
                "alertstate": "firing",
                "compose_service": "redis",
            }
        },
    ]
    assert alert_problems(alerts) == [
        "ContainerRestarted redis: firing",
        "HighLatency gateway: pending",
    ]
