"""The service map: what each component does, what it calls, and its limits.

What a team keeps in a service catalog or a runbook, written by hand. It
describes the system as built, never a fault; tests/test_topology.py checks
its numbers against compose.yaml and the services' settings, so it can't
drift from the real system unnoticed.
"""

TOPOLOGY = """\
Kinnow Pay's shop: customers browse products, place orders and pay by card.

Request path: client -> gateway -> orders -> payments -> bank-api (the bank)

gateway: the public entry point. Forwards every request to orders
  (http://orders:8001) and gives up after 5 s.

orders: products, orders and starting payments.
  - Database: orders-db (Postgres database "orders"), pool of 5 connections
    plus 5 extra under load; each statement may run at most 2 s.
  - Cache: Redis at host "cache", for product lists; gives up after 1 s and
    reads the database instead when the cache doesn't answer.
  - Calls payments (http://payments:8080) to charge an order; gives up after 4 s.
  - Limits: 1 CPU, 256 MB of memory, no swap.

payments: charges cards (Java, Spring Boot).
  - Database: payments-db (Postgres database "payments"), pool of 10
    connections; a request waits at most 3 s for one.
  - Calls the bank's card API (host "bank-api"): 1 s to connect, 3 s to answer.
  - Limits: 1 CPU, 768 MB of memory; the JVM heap may use up to 50% of it,
    G1 garbage collector; the JVM exits on running out of heap, and Docker
    restarts it.

postgres: one Postgres server holding both databases, orders-db and
  payments-db. Limit: 2 CPUs.

redis: the cache for orders.

bank-api: the card network's API, run by another company. Only our side of
  the calls is visible (payments' calls to it); its own logs and metrics are not.

Every component runs in a container; Docker restarts one that exits.
"""
