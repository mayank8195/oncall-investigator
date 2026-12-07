"""Tests for orders.

Nothing outside the process is needed. Postgres is replaced by an in-memory
SQLite database, and Redis and payments by small fakes.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.cache import get_cache
from app.db import Base, get_session
from app.main import app
from app.models import Product
from app.payments import PaymentsError, PaymentsTimeout, get_payments

CARD = {"card_number": "4111111111111111"}


class FakeCache:
    """A cache held in memory. With `broken=True` it behaves like Redis being down."""

    def __init__(self, broken: bool = False) -> None:
        self.broken = broken
        self.stored = None
        self.reads = 0

    def get_products(self):
        self.reads += 1
        return None if self.broken else self.stored

    def set_products(self, products) -> None:
        if not self.broken:
            self.stored = products


class FakePayments:
    """Stands in for the payments service. `outcome` is what a charge does."""

    def __init__(self, outcome=True) -> None:
        self.outcome = outcome
        self.calls = []

    def charge(self, **kwargs) -> bool:
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.fixture
def session_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        session.add(
            Product(
                id=1, name="Kinnow crate", price_paise=49900, merchant_id="MRC000001"
            )
        )
        session.commit()
    return factory


@pytest.fixture
def cache():
    return FakeCache()


@pytest.fixture
def payments():
    return FakePayments()


@pytest.fixture
def client(session_factory, cache, payments):
    def override_session():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_cache] = lambda: cache
    app.dependency_overrides[get_payments] = lambda: payments
    yield TestClient(app)
    app.dependency_overrides.clear()


def create_order(client) -> dict:
    response = client.post(
        "/orders",
        json={"customer_email": "asha@example.com", "product_id": 1, "quantity": 2},
    )
    assert response.status_code == 201
    return response.json()


def test_health_says_ok(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_ready_when_the_database_answers(client):
    assert client.get("/ready").json() == {"status": "ready"}


def test_products_come_from_the_database_then_from_the_cache(client, cache):
    first = client.get("/products").json()
    assert first == [
        {
            "id": 1,
            "name": "Kinnow crate",
            "price_paise": 49900,
            "merchant_id": "MRC000001",
        }
    ]
    assert cache.stored == first

    cache.stored = [
        {"id": 9, "name": "From cache", "price_paise": 1, "merchant_id": "MRC000009"}
    ]
    assert client.get("/products").json()[0]["name"] == "From cache"


def test_products_still_work_when_the_cache_is_down(client, cache):
    cache.broken = True

    response = client.get("/products")

    assert response.status_code == 200
    assert response.json()[0]["name"] == "Kinnow crate"


def test_order_amount_is_price_times_quantity(client):
    order = create_order(client)

    assert order["amount_paise"] == 99800
    assert order["status"] == "pending"
    assert order["merchant_id"] == "MRC000001"


def test_order_for_unknown_product_is_404(client):
    response = client.post(
        "/orders",
        json={"customer_email": "asha@example.com", "product_id": 999, "quantity": 1},
    )

    assert response.status_code == 404


def test_orders_are_listed_by_customer_newest_first(client):
    first = create_order(client)
    second = create_order(client)

    listed = client.get("/orders", params={"customer_email": "asha@example.com"}).json()

    assert [order["id"] for order in listed] == [second["id"], first["id"]]
    assert (
        client.get("/orders", params={"customer_email": "nobody@example.com"}).json()
        == []
    )


def test_unknown_order_is_404(client):
    assert client.get("/orders/999").status_code == 404


def test_approved_payment_marks_the_order_paid(client, payments):
    order = create_order(client)

    response = client.post(
        f"/orders/{order['id']}/pay", json=CARD, headers={"X-Request-ID": "abc123"}
    )

    assert response.json()["status"] == "paid"
    assert payments.calls == [
        {
            "order_id": order["id"],
            "amount_paise": 99800,
            "card_number": "4111111111111111",
            "merchant_id": "MRC000001",
            "request_id": "abc123",
        }
    ]


def test_declined_payment_marks_the_order_failed(client, payments):
    payments.outcome = False
    order = create_order(client)

    response = client.post(f"/orders/{order['id']}/pay", json=CARD)

    assert response.status_code == 200
    assert response.json()["status"] == "payment_failed"


def test_paying_twice_is_refused(client, payments):
    order = create_order(client)
    client.post(f"/orders/{order['id']}/pay", json=CARD)

    response = client.post(f"/orders/{order['id']}/pay", json=CARD)

    assert response.status_code == 409
    assert len(payments.calls) == 1


def test_payments_timeout_becomes_504_and_the_order_stays_pending(client, payments):
    payments.outcome = PaymentsTimeout("too slow")
    order = create_order(client)

    response = client.post(f"/orders/{order['id']}/pay", json=CARD)

    assert response.status_code == 504
    assert client.get(f"/orders/{order['id']}").json()["status"] == "pending"


def test_payments_failure_becomes_502(client, payments):
    payments.outcome = PaymentsError("payments answered 500")
    order = create_order(client)

    response = client.post(f"/orders/{order['id']}/pay", json=CARD)

    assert response.status_code == 502


def test_no_endpoint_leaves_a_transaction_open(session_factory, cache, payments):
    # An open transaction keeps its connection out of the pool until FastAPI
    # closes the session, which in a backlog can take many seconds (D58)
    left_open = []

    def recording_session():
        with session_factory() as session:
            try:
                yield session
            finally:
                # Runs once the endpoint has returned, or raised (the 404)
                left_open.append(session.in_transaction())

    app.dependency_overrides[get_session] = recording_session
    app.dependency_overrides[get_cache] = lambda: cache
    app.dependency_overrides[get_payments] = lambda: payments
    try:
        client = TestClient(app)
        order = create_order(client)
        client.get("/ready")
        client.get("/products")
        client.get("/orders", params={"customer_email": "asha@example.com"})
        client.get(f"/orders/{order['id']}")
        client.post(f"/orders/{order['id']}/pay", json=CARD)
        client.get("/orders/999")  # 404 inside the transaction
    finally:
        app.dependency_overrides.clear()

    assert left_open == [False] * 7


def test_sampling_keeps_the_sampled_share_only(client, monkeypatch):
    from app import internal, sampling

    monkeypatch.setattr(sampling, "_samples", [])
    monkeypatch.setattr(internal, "current", dict(internal.DEFAULTS))
    client.get("/products")
    assert sampling.kept() == 0  # off by default

    internal.current["response_sample_rate"] = 1.0
    client.get("/products")
    client.get("/orders", params={"customer_email": "asha@example.com"})
    assert sampling.kept() == 2


def test_ranking_reorders_only_when_switched_on(client, session_factory, monkeypatch):
    from app import internal
    from app.models import Product

    with session_factory() as session:
        session.add(
            Product(id=2, name="Mango box", price_paise=99, merchant_id="MRC000002")
        )
        session.commit()
    monkeypatch.setattr(internal, "current", dict(internal.DEFAULTS))
    assert [p["id"] for p in client.get("/products").json()] == [1, 2]

    internal.current["ranking_iterations"] = 50
    ranked = [p["id"] for p in client.get("/products").json()]
    assert sorted(ranked) == [1, 2]  # same products, possibly reordered


def test_old_path_warns_only_on_its_share(client, monkeypatch):
    import warnings

    from app import internal

    monkeypatch.setattr(internal, "current", dict(internal.DEFAULTS))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        client.get("/products")
    assert not [w for w in caught if w.category is DeprecationWarning]  # off by default

    internal.current["legacy_path_rate"] = 1.0
    with pytest.warns(DeprecationWarning, match="utcnow"):
        client.get("/products")


def test_search_index_job_runs_without_telemetry_settings(monkeypatch):
    from app import internal, jobs

    started = []

    class FinishedChild:
        returncode = 0

        def __init__(self, args, env):
            started.append((args, env))

        def poll(self):
            return 0

    monkeypatch.setattr(jobs.subprocess, "Popen", FinishedChild)
    monkeypatch.setattr(internal, "current", dict(internal.DEFAULTS))
    monkeypatch.setenv("OTEL_SERVICE_NAME", "orders")
    monkeypatch.setenv("PYTHONPATH", "/opentelemetry/auto_instrumentation")
    jobs.run_search_index()

    args, env = started[0]
    assert args[1:] == ["-m", "app.search_index"]
    assert env["OTEL_SDK_DISABLED"] == "true"
    assert "OTEL_SERVICE_NAME" not in env and "PYTHONPATH" not in env


def test_switching_the_job_off_stops_a_running_rebuild(monkeypatch):
    from app import internal, jobs

    class RunningChild:
        returncode = None
        terminated = False

        def __init__(self, args, env):
            RunningChild.instance = self

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self):
            return -15

    monkeypatch.setattr(jobs.subprocess, "Popen", RunningChild)
    monkeypatch.setattr(jobs, "TICK_SECONDS", 0)
    monkeypatch.setattr(internal, "current", dict(internal.DEFAULTS))  # interval 0: off
    jobs.run_search_index()
    assert RunningChild.instance.terminated


def test_search_index_rebuild_indexes_every_document():
    from app import search_index

    assert search_index.rebuild(rounds=1) > 100
