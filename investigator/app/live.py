"""The live source: asks the running system's backends (PROJECT.md 3.3)."""

from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from app import config
from app.source import STEP, Series, SourceError, Window


class LiveSource:
    def __init__(
        self,
        prometheus_url: str = config.PROMETHEUS_URL,
        client: httpx.Client | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._prometheus = prometheus_url
        self._client = client or httpx.Client(timeout=config.QUERY_TIMEOUT_SECONDS + 2)
        self._now = now

    def metric(self, query: str, window: Window) -> list[Series]:
        # Never past now: asked about the future, Prometheus repeats the last
        # value for up to 5 minutes, which would look like data
        end = min(window.end, self._now())
        if end <= window.start:
            return []
        answer = self._get(
            f"{self._prometheus}/api/v1/query_range",
            {
                "query": query,
                "start": window.start.timestamp(),
                "end": end.timestamp(),
                "step": STEP.total_seconds(),
                # Prometheus stops the query itself, so it doesn't keep working
                # after we have given up
                # In seconds: Prometheus reads a plain number as seconds, but
                # can't read "10.0s"
                "timeout": config.QUERY_TIMEOUT_SECONDS,
            },
        )
        series = [
            Series(
                labels=result["metric"],
                points=[
                    (datetime.fromtimestamp(time, UTC), float(value))
                    for time, value in result["values"]
                ],
            )
            for result in answer["data"]["result"]
        ]
        # Always in the same order, so the same data gives the same text
        return sorted(series, key=lambda one: sorted(one.labels.items()))

    def _get(self, url: str, params: dict) -> dict:
        try:
            response = self._client.get(url, params=params)
        except httpx.HTTPError as error:
            raise SourceError(f"Prometheus did not answer: {error!r}") from error
        if response.status_code != 200:
            try:
                reason = response.json()["error"]
            except (ValueError, KeyError):
                reason = response.text[:200]
            raise SourceError(f"Prometheus answered {response.status_code}: {reason}")
        return response.json()
