"""Run SQL in the Postgres container, as an engineer with a database shell would.

psql runs inside the container (`docker compose exec`), like faults/internal.py:
Postgres's port is not published, and the container already trusts its own
local connections. The SQL is an argument, never stdin (see internal.py).
"""

import subprocess

from changefeed.deploy import COMPOSE


def _psql(database: str, user: str, sql: list[str]) -> list[str]:
    commands = [arg for statement in sql for arg in ("-c", statement)]
    return [
        "psql",
        "-X",
        "-q",
        "-A",
        "-t",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        user,
        "-d",
        database,
        *commands,
    ]


def run(database: str, user: str, *sql: str, timeout: float = 120) -> str:
    """Run statements one after another, wait for them, and return what they print."""
    try:
        result = subprocess.run(
            [*COMPOSE, "exec", "-T", "postgres", *_psql(database, user, list(sql))],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"psql on {database}: no answer in {timeout:g} s") from None
    if result.returncode != 0:
        raise RuntimeError(f"psql on {database} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def start(database: str, user: str, application_name: str, *sql: str) -> None:
    """Start statements in the background and return at once; they keep running
    in the container. Postgres shows the session under application_name."""
    result = subprocess.run(
        [
            *COMPOSE,
            "exec",
            "-d",
            "-e",
            f"PGAPPNAME={application_name}",
            "postgres",
            *_psql(database, user, list(sql)),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"could not start psql on {database}: {result.stderr.strip()}"
        )


def shell(command: str) -> None:
    """Run a shell command in the Postgres container."""
    result = subprocess.run(
        [*COMPOSE, "exec", "-T", "postgres", "sh", "-c", command],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"command in postgres failed: {result.stderr.strip()}")
