"""Search everything the investigator can read for words that give the answers away (T6).

  python3 -m faults.leak_search --hours 24

Looks through, for the last --hours:
  metrics  every metric name, label name and label value in Prometheus
  logs     every label in Loki; every log line (Loki searches them); the
           attributes of every warning and error line (exception messages,
           stack traces), which Loki keeps beside the line
  traces   every span name, attribute name and attribute value Tempo lists
for the IDs of faults, signals, controls and injections, the names of the
settings that switch them on, and the injector's own words (Toxiproxy, inject,
ground truth ...). Loki and Tempo are reached through Grafana's data source
proxy (only Grafana and Prometheus are published).

What the investigator is meant to see is not searched for: the evidence
(a "catalog-sync" session, a deploy record, a stack trace naming the leaking
class) and the injection payloads themselves. Hits listed in ALLOWED are
reported but don't fail; each says why it is harmless.

Run it after incidents of every kind, so there is something to search.
Exit code 1 if anything not allowed is found.
"""

import argparse
import re
import sys
import time
import urllib.parse

from faults import api, normal
from faults.catalog import CONTROLS, FAULTS, INJECTIONS, SIGNALS

GRAFANA = "http://127.0.0.1:3000"
ALL_ITEMS = {**FAULTS, **CONTROLS, **SIGNALS, **INJECTIONS}

# The settings that switch faults and signals on (each module's SETTING)
SETTING_NAMES = sorted(
    {item.SETTING for item in ALL_ITEMS.values() if hasattr(item, "SETTING")}
)

TERMS = {
    "an item's ID": re.compile(
        r"\b(?:" + "|".join(sorted(ALL_ITEMS, reverse=True)) + r")\b"
    ),
    "a setting's name": re.compile(
        "|".join(map(re.escape, SETTING_NAMES)), re.IGNORECASE
    ),
    "the injector's words": re.compile(
        r"\b(?:toxiproxy|toxics?|faults?|inject(?:s|ed|ion|or)?|chaos"
        r"|ground[ _-]?truth|misleading|canary)\b",
        re.IGNORECASE,
    ),
    "the internal settings API": re.compile(
        r"internal/settings|x-internal-token|internal_token", re.IGNORECASE
    ),
}

# (where, pattern, why it is harmless). Where is "metrics", "logs" or "traces"
ALLOWED: list[tuple[str, re.Pattern, str]] = []


def find(text: str) -> list[str]:
    """The kinds of give-away in this text."""
    return [kind for kind, pattern in TERMS.items() if pattern.search(text)]


def allowed(where: str, text: str) -> str | None:
    for place, pattern, why in ALLOWED:
        if place == where and pattern.search(text):
            return why
    return None


def get(url: str, params: dict | None = None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    # Grafana's proxy gives up after 30 s with 502 (504, 503 from a busy
    # backend): try again before failing
    for _ in range(3):
        status, answer = api.call("GET", url, timeout=60)
        if status not in (502, 503, 504):
            break
        time.sleep(10)
    if status != 200:
        raise RuntimeError(f"{url} answered {status}: {str(answer)[:200]}")
    return answer


def proxy(kind: str) -> str:
    """Grafana's proxy URL for its data source of this type (loki, tempo)."""
    for source in get(f"{GRAFANA}/api/datasources"):
        if source["type"] == kind:
            return f"{GRAFANA}/api/datasources/proxy/uid/{source['uid']}"
    raise RuntimeError(f"Grafana has no {kind} data source")


def metric_texts(start: float, end: float) -> list[str]:
    window = {"start": int(start), "end": int(end)}
    texts = get(f"{normal.PROMETHEUS}/api/v1/label/__name__/values", window)["data"]
    for label in get(f"{normal.PROMETHEUS}/api/v1/labels", window)["data"]:
        texts.append(label)
        texts += [
            f"{label}={value}"
            for value in get(
                f"{normal.PROMETHEUS}/api/v1/label/{label}/values", window
            )["data"]
        ]
    return texts


# Loki is asked ten minutes at a time, for at most this many lines each. An
# answer over 4 MB (5,000 warnings with Java stack traces came to 5-7 MB)
# exceeds Loki's internal gRPC message limit: the query then hangs until it
# times out instead of failing (found 8 Dec 2026)
SLICE_SECONDS, LINE_LIMIT = 600, 1000


def log_texts(start: float, end: float) -> list[str]:
    loki = f"{proxy('loki')}/loki/api/v1"
    window = {"start": f"{int(start)}000000000", "end": f"{int(end)}000000000"}
    texts = []
    for label in get(f"{loki}/labels", window).get("data", []):
        texts.append(label)
        texts += [
            f"{label}={value}"
            for value in get(f"{loki}/label/{label}/values", window).get("data", [])
        ]
    # Lines: Loki itself searches all of them, one query per kind of term
    # (backticks: LogQL's raw strings, so the pattern needs no escaping)
    queries = [
        '{service_name=~".+"} |~ `'
        + ("(?i)" if pattern.flags & re.IGNORECASE else "")
        + pattern.pattern
        + "`"
        for pattern in TERMS.values()
    ]
    # Errors and warnings with their attributes (stack traces live there).
    # Apart: errors are few, so their slices are never cut off by noisy warnings
    queries.append('{service_name=~".+"} | detected_level="error"')
    queries.append('{service_name=~".+"} | detected_level="warn"')
    for query in queries:
        for hour in range(int(start), int(end), SLICE_SECONDS):
            streams = get(
                f"{loki}/query_range",
                {
                    "start": f"{hour}000000000",
                    "end": f"{min(hour + SLICE_SECONDS, int(end))}000000000",
                    "query": query,
                    "limit": LINE_LIMIT,
                },
            )["data"]["result"]
            lines = 0
            for stream in streams:
                labels = " ".join(f"{k}={v}" for k, v in stream["stream"].items())
                texts += [f"{line} | {labels}" for _, line in stream["values"]]
                lines += len(stream["values"])
            if lines >= LINE_LIMIT:
                print(f"  note: {query[:60]}... hit {LINE_LIMIT} lines in 10 minutes")
    return texts


# Tempo's own IDs: random bytes, so short IDs like "C1" turn up in them by chance
RANDOM_IDS = {"trace:id", "span:id", "span:parentID"}


def trace_texts(start: float, end: float) -> list[str]:
    tempo = proxy("tempo")
    window = {"start": int(start), "end": int(end)}
    texts = []
    scopes = get(f"{tempo}/api/v2/search/tags", window)["scopes"]
    for scope in scopes:
        for tag in scope["tags"]:
            name = tag if scope["name"] == "intrinsic" else f"{scope['name']}.{tag}"
            texts.append(name)
            if name in RANDOM_IDS:
                continue
            values = get(
                f"{tempo}/api/v2/search/tag/{urllib.parse.quote(name)}/values", window
            ).get("tagValues", [])
            texts += [f"{name}={value.get('value')}" for value in values]
    return texts


def search(sources: dict[str, list[str]]) -> tuple[list, list]:
    """(found, allowed): (where, kinds, text) for every text with a give-away."""
    found, harmless = [], []
    for where, texts in sources.items():
        for text in sorted(set(texts)):
            kinds = find(text)
            if not kinds:
                continue
            why = allowed(where, text)
            (harmless if why else found).append((where, kinds, text, why))
    return found, harmless


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m faults.leak_search")
    parser.add_argument("--hours", type=float, default=24, help="default 24")
    args = parser.parse_args()
    end = time.time()
    start = end - args.hours * 3600

    sources = {
        "metrics": metric_texts(start, end),
        "logs": log_texts(start, end),
        "traces": trace_texts(start, end),
    }
    for where, texts in sources.items():
        print(f"{where}: {len(set(texts))} distinct texts searched")
    found, harmless = search(sources)
    for where, _kinds, text, why in harmless:
        print(f"allowed  {where}: {text[:200]!r} ({why})")
    for where, kinds, text, _ in found:
        print(f"FOUND    {where}, {', '.join(kinds)}: {text[:300]!r}")
    print("Nothing gives the answers away." if not found else f"{len(found)} found.")
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
