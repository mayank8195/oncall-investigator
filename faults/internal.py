"""Read and change a service's runtime settings through its internal API.

The API's port is not published (D49), so the request runs inside the
service's own container (`docker compose exec`): there the service is
localhost and the shared secret is already in the environment, so the secret
never leaves the container. Being able to run commands in the containers is
the real permission here, as `kubectl exec` would be on Kubernetes.
"""

import json
import subprocess

from changefeed.deploy import COMPOSE

# What to run in each service's container: the image has Python, or curl.
# Arguments: the method, then the JSON body if there is one. Nothing is read
# from stdin: through `docker compose exec`, the end of an empty input did not
# always arrive in testing, and a command waiting for it hung. Both give up after 10 s,
# and on an error status print the service's answer and exit non-zero.
_PYTHON = """
import os, sys, urllib.error, urllib.request
body = sys.argv[2].encode() if len(sys.argv) > 2 else None
request = urllib.request.Request(
    "http://localhost:{port}/internal/settings", data=body, method=sys.argv[1],
    headers={{"Content-Type": "application/json", "X-Internal-Token": os.environ["INTERNAL_TOKEN"]}})
try:
    print(urllib.request.urlopen(request, timeout=10).read().decode())
except urllib.error.HTTPError as error:
    sys.exit(f"{{error.code}} {{error.read().decode()}}")
"""
# sh adds only the token header (from the container's environment); everything
# else arrives as arguments: -X METHOD [--data-binary BODY]
_CURL = (
    'exec curl -sS --fail-with-body --max-time 10 -H "Content-Type: application/json"'
    ' -H "X-Internal-Token: $INTERNAL_TOKEN" "$@" http://localhost:{port}/internal/settings'
)


def _command(service: str, method: str, body: str | None) -> list[str]:
    if service == "orders":
        return [
            "python",
            "-c",
            _PYTHON.format(port=8001),
            method,
            *([body] if body else []),
        ]
    if service == "payments":
        extra = ["--data-binary", body] if body else []
        return ["sh", "-c", _CURL.format(port=8080), "sh", "-X", method, *extra]
    raise ValueError(f"{service} has no internal settings API")


def _call(service: str, method: str, body: dict | None = None) -> dict:
    command = _command(service, method, json.dumps(body) if body is not None else None)
    try:
        result = subprocess.run(
            [*COMPOSE, "exec", "-T", service, *command],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{service} settings {method}: no answer in 30 s") from None
    if result.returncode != 0:
        # Python prints the answer to stderr; curl to stdout, its own error to stderr
        answer = f"{result.stdout.strip()} {result.stderr.strip()}".strip()
        raise RuntimeError(f"{service} settings {method} failed: {answer}")
    return json.loads(result.stdout)


def read(service: str) -> dict:
    return _call(service, "GET")


def change(service: str, values: dict) -> dict:
    """Set some settings; the service refuses unknown names and wrong types."""
    return _call(service, "PATCH", values)


def reset(service: str) -> dict:
    """Every setting back to its default; safe to repeat."""
    return _call(service, "DELETE")
