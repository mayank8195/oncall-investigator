"""A source with fixed answers, shaped like a slow-bank incident at 09:30 UTC."""

from datetime import UTC, datetime, timedelta

from app.source import (
    ChangeRecord,
    LogLine,
    Logs,
    Series,
    SourceError,
    Span,
    TraceMatch,
    Window,
)

ALERT = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)
# When the investigation starts: 5 minutes after the alert
AS_OF = datetime(2026, 12, 11, 9, 35, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return ALERT + timedelta(seconds=seconds)


class FakeSource:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.asked: list[tuple] = []

    def metric(self, query: str, window: Window) -> list[Series]:
        self._check(("metric", query, window))
        points = [(at(-600 + 15 * i), 0.09 if i < 40 else 2.4) for i in range(60)]
        return [Series({"server_address": "bank-api"}, points)]

    def logs(self, service: str, window: Window, level: str, contains: str) -> Logs:
        self._check(("logs", service, window, level, contains))
        line = LogLine(
            time=at(30),
            level="error",
            logger="com.kinnowpay.payments.charge.ChargeService",
            message="bank call failed: order_id=8133029 after 3000 ms",
            version="1.2.1",
            trace_id="0521f9f6848fb42a7bfacf78821e112a",
            exception_type="java.net.SocketTimeoutException",
            exception_message="Read timed out",
            stack="java.net.SocketTimeoutException: Read timed out\n\tat java.net.Socket.read(Socket.java:1)",
        )
        return Logs([line, line], 412)

    def changes(self, window: Window) -> list[ChangeRecord]:
        self._check(("changes", window))
        return [
            ChangeRecord(
                at(-300),
                "orders",
                "deploy",
                {
                    "version": "1.0.2",
                    "previous_version": "1.0.1",
                    "author": "asha.k",
                    "changes": {"CACHE_TTL_SECONDS": {"from": None, "to": "90"}},
                    "message": "Cache product lists longer",
                    "result": "succeeded",
                },
            ),
            ChangeRecord(at(-290), "orders", "exit", {"exit_code": 143}),
        ]

    def find_traces(
        self, service, window, min_seconds, errors_only
    ) -> list[TraceMatch]:
        self._check(("find_traces", service, window, min_seconds, errors_only))
        return [
            TraceMatch(
                "0521f9f6848fb42a7bfacf78821e112a",
                at(40),
                "gateway: POST /orders/{order_id}/pay",
                "POST /charges",
                2.45,
                False,
            )
        ]

    def trace(self, trace_id: str) -> list[Span]:
        self._check(("trace", trace_id))
        return [
            Span(
                "a1",
                "",
                "payments",
                "POST /charges",
                at(40),
                2.45,
                "",
                {"http.route": "/charges"},
            ),
            Span(
                "a2",
                "a1",
                "payments",
                "POST",
                at(40.01),
                2.4,
                "",
                {"server.address": "bank-api"},
            ),
            Span(
                "a3",
                "a1",
                "payments",
                "SELECT payments.charges",
                at(40.005),
                0.001,
                "",
                {
                    "db.statement": "select c1_0.id from charges c1_0 where c1_0.order_id=?"
                },
            ),
        ]

    def _check(self, question: tuple) -> None:
        self.asked.append(question)
        if self.fail:
            raise SourceError("Loki did not answer: ConnectError('connection refused')")
