"""Run SQL in the Postgres container, as an engineer with a database shell would.

psql runs inside the container (`docker compose exec`), like faults/internal.py:
Postgres's port is not published, and the container already trusts its own
local connections. The SQL is an argument, never stdin (see internal.py).
"""

import shlex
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


def _start(application_name: str, command: list[str]) -> None:
    """Start a command in the Postgres container in the background and return
    at once. Postgres shows its sessions under application_name."""
    result = subprocess.run(
        [
            *COMPOSE,
            "exec",
            "-d",
            "-e",
            f"PGAPPNAME={application_name}",
            "postgres",
            *command,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"could not start {application_name} in postgres: {result.stderr.strip()}"
        )


def start(database: str, user: str, application_name: str, *sql: str) -> None:
    """Start statements in the background and return at once; they keep running
    in the container."""
    _start(application_name, _psql(database, user, list(sql)))


def repeat(
    database: str,
    user: str,
    application_name: str,
    every_seconds: int,
    pid_file: str,
    *sql: str,
) -> None:
    """Run statements again and again in the background, every_seconds apart
    (counted from the end of each run), until the loop is stopped. The loop's
    process ID goes to pid_file, for stop_recorded()."""
    psql = shlex.join(_psql(database, user, list(sql)))
    loop = (
        f"echo $$ > {pid_file};"
        f" while true; do {psql} > /dev/null; sleep {every_seconds}; done"
    )
    _start(application_name, ["sh", "-c", loop])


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


def stop_recorded(pid_file: str, name: str) -> None:
    """Stop the process whose ID is in pid_file, if it is still there and still
    the named program (an ID can be reused by another process), then forget it.
    Never stop processes here by matching their command line: `pkill -f` once
    hit a Postgres server process, and Postgres treats any such kill as a crash
    and restarts every connection (found 6 Dec 2026)."""
    shell(
        f"if [ -f {pid_file} ]; then pid=$(cat {pid_file});"
        f' [ "$(cat /proc/$pid/comm 2>/dev/null)" = {name} ] && kill "$pid";'
        f" rm -f {pid_file}; fi; true"
    )
