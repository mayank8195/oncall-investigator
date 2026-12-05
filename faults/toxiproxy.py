"""Toxiproxy's control API: add and remove toxics on a route.

A toxic is a rule Toxiproxy applies to the traffic on one route (a "proxy" in
its words), such as "hold every answer back by 2 seconds". The routes are set
up when Toxiproxy starts, from compose/toxiproxy.json.
"""

import os

from faults import api

URL = os.environ.get("TOXIPROXY_URL", "http://127.0.0.1:8474")


def add_toxic(
    proxy: str, name: str, kind: str, attributes: dict, stream: str = "downstream"
) -> None:
    """Add a toxic. "downstream" is the traffic coming back from the upstream server."""
    status, answer = api.call(
        "POST",
        f"{URL}/proxies/{proxy}/toxics",
        {
            "name": name,
            "type": kind,
            "stream": stream,
            "toxicity": 1.0,
            "attributes": attributes,
        },
    )
    if status != 200:
        raise RuntimeError(
            f"Toxiproxy refused toxic {name!r} on {proxy!r}: {status} {answer}"
        )


def remove_toxic(proxy: str, name: str) -> None:
    """Remove a toxic. One that is not there counts as removed, so this is safe to repeat."""
    status, answer = api.call("DELETE", f"{URL}/proxies/{proxy}/toxics/{name}")
    if status not in (204, 404):
        raise RuntimeError(
            f"Toxiproxy could not remove toxic {name!r} on {proxy!r}: {status} {answer}"
        )
