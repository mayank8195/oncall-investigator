"""Runtime settings: values operators can change while the service runs, without a restart.

  GET    /internal/settings   the current values
  PATCH  /internal/settings   change some of them: {"name": value, ...}
  DELETE /internal/settings   every setting back to its default

Internal only (PROJECT.md D49): the port is not published and the gateway does
not route here, and every call must carry the X-Internal-Token header matching
INTERNAL_TOKEN. With no INTERNAL_TOKEN set, the API refuses everything. Calls
are left out of traces and request metrics (OTEL_PYTHON_FASTAPI_EXCLUDED_URLS)
and are not logged.
"""

import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException

from app import config

# Every setting and its default. Code reads the live value from `current`.
DEFAULTS: dict[str, bool | int | float] = {
    # Share of product and order lists kept for offline checks (app/sampling.py)
    "response_sample_rate": 0.0,
    # Iterations of the product list's popularity ranking (app/ranking.py)
    "ranking_iterations": 0,
    # Share of product lists that take the old code path (app/legacy.py)
    "legacy_path_rate": 0.0,
    # Seconds between search index rebuilds; 0 never runs one (app/jobs.py)
    "search_index_interval_seconds": 0,
}
current: dict[str, bool | int | float] = dict(DEFAULTS)


def check_token(x_internal_token: Annotated[str | None, Header()] = None) -> None:
    expected = config.INTERNAL_TOKEN
    # compare_digest takes the same time however much of the token matches,
    # so the time to answer gives nothing away
    if (
        not expected
        or x_internal_token is None
        or not hmac.compare_digest(x_internal_token, expected)
    ):
        raise HTTPException(status_code=403, detail="forbidden")


router = APIRouter(prefix="/internal/settings", dependencies=[Depends(check_token)])


@router.get("")
def read_settings() -> dict[str, bool | int | float]:
    return current


@router.patch("")
def change_settings(changes: dict[str, Any]) -> dict[str, bool | int | float]:
    """Change only known settings, each to a value of its own type; all or nothing."""
    unknown = sorted(set(changes) - set(DEFAULTS))
    if unknown:
        raise HTTPException(
            status_code=400, detail=f"unknown settings: {', '.join(unknown)}"
        )
    for name, value in changes.items():
        # bool is a kind of int in Python, so compare exact types; a whole
        # number is fine where a decimal is expected
        wanted = type(DEFAULTS[name])
        if type(value) is not wanted and not (wanted is float and type(value) is int):
            raise HTTPException(
                status_code=400, detail=f"{name} must be {wanted.__name__}"
            )
    current.update(
        {name: type(DEFAULTS[name])(value) for name, value in changes.items()}
    )
    return current


@router.delete("")
def reset_settings() -> dict[str, bool | int | float]:
    current.clear()
    current.update(DEFAULTS)
    return current
