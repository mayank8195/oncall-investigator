"""Watch Docker for container starts, exits and out-of-memory kills, and append
each to the change feed (changes.jsonl), next to the deploy records.

It reads the Docker daemon's event stream through its socket: the same stream
`docker events` prints. Only this Compose project's long-running containers
count; one-off containers (`make load`, `make check-config`) are skipped.

Standard library only, so it runs on a plain Python image.
"""

import http.client
import json
import os
import socket
import time
import urllib.parse
from datetime import UTC, datetime

SOCKET = "/var/run/docker.sock"
CHANGES_FILE = os.environ.get("CHANGES_FILE", "/data/changes.jsonl")
PROJECT = os.environ.get("COMPOSE_PROJECT", "oncall-investigator")
ACTIONS = ["start", "die", "oom"]


class DockerConnection(http.client.HTTPConnection):
    """HTTP over the Docker daemon's Unix socket instead of a network port."""

    def __init__(self):
        super().__init__("localhost")

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(SOCKET)


def docker_get(path: str) -> dict:
    connection = DockerConnection()
    connection.request("GET", path)
    return json.loads(connection.getresponse().read())


def record_for(event: dict) -> dict | None:
    """Turn one Docker event into a change-feed record, or None to skip it."""
    attributes = event.get("Actor", {}).get("Attributes", {})
    if attributes.get("com.docker.compose.oneoff") == "True":
        return None
    seconds, nanos = divmod(int(event["timeNano"]), 1_000_000_000)
    when = datetime.fromtimestamp(seconds, UTC).replace(microsecond=nanos // 1000)
    record = {
        "time": when.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "kind": "container",
        "action": event["Action"],
        "service": attributes.get("com.docker.compose.service"),
        "container": attributes.get("name"),
        "image": attributes.get("image"),
    }
    if event["Action"] == "die":
        record["exit_code"] = int(attributes.get("exitCode", -1))
    if event["Action"] == "start":
        # Docker counts the restarts it made itself (restart: unless-stopped);
        # a start by hand or by Compose does not add to it
        details = docker_get(f"/containers/{event['Actor']['ID']}/json")
        record["restart_count"] = details.get("RestartCount", 0)
    return record


def watch() -> None:
    filters = json.dumps(
        {
            "type": ["container"],
            "event": ACTIONS,
            "label": [f"com.docker.compose.project={PROJECT}"],
        }
    )
    connection = DockerConnection()
    connection.request("GET", "/events?filters=" + urllib.parse.quote(filters))
    response = connection.getresponse()
    print(f"watching {PROJECT}: {', '.join(ACTIONS)} -> {CHANGES_FILE}", flush=True)
    # One JSON object per line, for as long as the connection stays open
    while line := response.readline():
        record = record_for(json.loads(line))
        if record is None:
            continue
        with open(CHANGES_FILE, "a") as feed:
            feed.write(json.dumps(record) + "\n")
        print(json.dumps(record), flush=True)


if __name__ == "__main__":
    # If the daemon closes the stream (it restarted, say), connect again
    while True:
        try:
            watch()
        except OSError as error:
            print(f"lost the event stream ({error}); retrying in 5 s", flush=True)
        time.sleep(5)
