"""Deploy a change to one service, and record it in the change feed.

A deploy here means: new settings (environment variables) and/or a new version
for one service, the service's container recreated with them, a check that
they arrived, and one line appended to changefeed/data/changes.jsonl. That is
the deploy history a real team keeps, and what the investigator reads to ask
"what changed just before this started?".

  python3 changefeed/deploy.py gateway DOWNSTREAM_TIMEOUT_SECONDS=1 -m "Fail over to orders faster"
  python3 changefeed/deploy.py payments --version 1.4.0 -m "New charge flow"
  python3 changefeed/deploy.py gateway --unset DOWNSTREAM_TIMEOUT_SECONDS -m "Roll back"
  python3 changefeed/deploy.py gateway --reset -m "Back to the defaults"

The settings live in compose/deploys/<service>.env, which compose.yaml reads
if it exists. A setting that compose.yaml itself sets for the service cannot
be changed this way (Compose gives compose.yaml's value priority); the check
after the restart reports it.

A deploy that fails (the service does not come back healthy, or a setting did
not arrive) is rolled back: the previous settings are put back and the service
recreated with them (PROJECT.md D52). The record says "failed" and whether the
rollback worked.

Standard library only. Run from anywhere; paths are relative to this file.
"""

import argparse
import json
import subprocess
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMPOSE = ["docker", "compose", "-f", str(REPO / "compose" / "compose.yaml")]
DEPLOYS = REPO / "compose" / "deploys"
CHANGES = REPO / "changefeed" / "data" / "changes.jsonl"

VERSION_KEY = "OTEL_RESOURCE_ATTRIBUTES"
FIRST_VERSION = "1.0.0"
SERVICES = ("gateway", "orders", "payments", "mock-bank")


def read_env(path: Path) -> dict[str, str]:
    """Read KEY=VALUE lines; a missing file is an empty one."""
    if not path.exists():
        return {}
    settings = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            key, _, value = line.partition("=")
            settings[key.strip()] = value.strip()
    return settings


def write_env(path: Path, settings: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Written by changefeed/deploy.py. Do not edit by hand: deploy instead."]
    lines += [f"{key}={value}" for key, value in sorted(settings.items())]
    path.write_text("\n".join(lines) + "\n")


def version_of(settings: dict[str, str]) -> str:
    """The service.version inside OTEL_RESOURCE_ATTRIBUTES, if any."""
    for pair in settings.get(VERSION_KEY, "").split(","):
        key, _, value = pair.partition("=")
        if key.strip() == "service.version":
            return value.strip()
    return FIRST_VERSION


def next_patch(version: str) -> str:
    """1.0.3 -> 1.0.4"""
    major, minor, patch = (version.split(".") + ["0", "0"])[:3]
    return f"{major}.{minor}.{int(patch) + 1}"


def next_minor(version: str) -> str:
    """1.0.3 -> 1.1.0"""
    major, minor = (version.split(".") + ["0"])[:2]
    return f"{major}.{int(minor) + 1}.0"


def parse_assignments(items: list[str]) -> dict[str, str]:
    settings = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise SystemExit(f"not a KEY=VALUE setting: {item!r}")
        settings[key] = value
    return settings


def container_env(service: str) -> dict[str, str]:
    """The environment the running container actually has."""
    container = subprocess.run(
        [*COMPOSE, "ps", "-q", service], capture_output=True, text=True, check=True
    ).stdout.strip()
    raw = subprocess.run(
        ["docker", "inspect", "--format", "{{json .Config.Env}}", container],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return dict(entry.partition("=")[::2] for entry in json.loads(raw))


def append_record(record: dict) -> None:
    CHANGES.parent.mkdir(parents=True, exist_ok=True)
    with CHANGES.open("a") as feed:
        feed.write(json.dumps(record) + "\n")


def recreate(service: str) -> str | None:
    """Recreate only this service (not the ones it depends on), and wait until
    it is healthy again. Compose recreates it because its settings changed.
    Returns what went wrong, or None."""
    result = subprocess.run(
        [*COMPOSE, "up", "--detach", "--no-deps", "--wait", service],
        capture_output=True,
        text=True,
        # A failed restart is recorded, not raised
        check=False,
    )
    if result.returncode == 0:
        return None
    return result.stderr.strip().splitlines()[-1] if result.stderr else "compose failed"


def deploy(
    service: str,
    changes: dict[str, str],
    *,
    unset: Iterable[str] = (),
    version: str | None = None,
    reset: bool = False,
    message: str = "",
    author: str = "operator",
) -> dict:
    """Apply the change, restart the service, check it, record it. Returns the record."""
    if service not in SERVICES:
        raise SystemExit(f"unknown service {service!r}; one of {', '.join(SERVICES)}")
    path = DEPLOYS / f"{service}.env"
    existed = path.exists()
    before = read_env(path)
    old_version = version_of(before)
    after = {} if reset else dict(before)
    for key in unset:
        after.pop(key, None)
    after.update(changes)
    new_version = version or next_patch(old_version)
    after[VERSION_KEY] = f"service.version={new_version}"

    started = datetime.now(UTC)
    write_env(path, after)
    problem = recreate(service)
    problems = [problem] if problem else []
    if not problems:
        actual = container_env(service)
        for key, value in after.items():
            if actual.get(key) != value:
                problems.append(
                    f"{key} is {actual.get(key)!r} in the container, not {value!r}: compose.yaml sets it"
                )
    outcome = "failed" if problems else "succeeded"

    rolled_back = None
    if problems:
        # Put the previous settings back, so a refused or broken change does
        # not stay in place for the next deploy to stumble on (D52)
        if existed:
            write_env(path, before)
        else:
            path.unlink()
        problem = recreate(service)
        rolled_back = problem is None
        if problem:
            problems.append(f"rollback: {problem}")

    keys = sorted(set(before) | set(after))
    record = {
        "time": started.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "kind": "deploy",
        "service": service,
        "version": new_version,
        "previous_version": old_version,
        "changes": {
            key: {"from": before.get(key), "to": after.get(key)}
            for key in keys
            if key != VERSION_KEY and before.get(key) != after.get(key)
        },
        "message": message,
        "author": author,
        "result": outcome,
        "duration_seconds": round((datetime.now(UTC) - started).total_seconds(), 1),
    }
    if problems:
        record["problems"] = problems
        record["rolled_back"] = rolled_back
    append_record(record)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deploy a change to one service and record it."
    )
    parser.add_argument("service", choices=SERVICES)
    parser.add_argument(
        "settings", nargs="*", metavar="KEY=VALUE", help="environment variables to set"
    )
    parser.add_argument(
        "--unset",
        action="append",
        default=[],
        metavar="KEY",
        help="drop an earlier deployed setting (repeatable)",
    )
    parser.add_argument(
        "--version", help="the new version (default: the next patch version)"
    )
    parser.add_argument(
        "--reset", action="store_true", help="drop every earlier deployed setting first"
    )
    parser.add_argument("-m", "--message", default="", help="what the deploy is for")
    parser.add_argument("--author", default="operator")
    args = parser.parse_args()

    record = deploy(
        args.service,
        parse_assignments(args.settings),
        unset=args.unset,
        version=args.version,
        reset=args.reset,
        message=args.message,
        author=args.author,
    )
    print(json.dumps(record, indent=2))
    sys.exit(0 if record["result"] == "succeeded" else 1)


if __name__ == "__main__":
    main()
