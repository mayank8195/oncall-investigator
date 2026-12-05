"""One JSON request over HTTP, for the APIs the injector talks to (Toxiproxy, Prometheus)."""

import json
import urllib.error
import urllib.request


def call(
    method: str, url: str, body: dict | None = None, timeout: float = 5
) -> tuple[int, object]:
    """Send one request. Returns the status code and the answer, decoded from JSON when it is JSON.

    An answer with an error status is returned, not raised: the caller knows which
    statuses are fine (a 404 when removing something already gone, for one). An API
    that cannot be reached at all still raises urllib.error.URLError.
    """
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        return status, json.loads(raw) if raw.strip() else None
    except ValueError:
        return status, raw.decode(errors="replace")
