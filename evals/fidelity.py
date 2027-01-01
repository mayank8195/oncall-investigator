"""Does a snapshot answer like the live system? (PROJECT.md 5C)

    uv run --directory investigator python ../evals/fidelity.py SNAPSHOT... [--questions 300]

Puts the same random tool calls to the live system and to the snapshot and
compares the text the agent would read, character by character. No model is
asked, so it costs nothing. Run it while the live stores still hold the
incident (Loki and Tempo keep two days).
"""

import argparse
import collections
import difflib
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "investigator"))

from app import tools
from app.live import LiveSource
from app.metrics import CATALOG
from app.snapshot import REACH, SERVICES, Snapshot
from app.tools import Investigation

TEXTS = ["", "", "", "timeout", "bank", "order", "connection", "failed"]


def question(rng: random.Random, latest: int) -> tuple[str, dict]:
    def window(kind: str) -> dict:
        start = rng.randint(-REACH[kind], latest)
        return {"start_minutes": start, "end_minutes": rng.randint(start + 1, 60)}

    name = rng.choice(
        ["query_metric"] * 3 + ["search_logs", "find_traces"] * 3 + ["list_changes"]
    )
    if name == "query_metric":
        metric = rng.choice(sorted(CATALOG))
        target = rng.choice(sorted(CATALOG[metric].targets))
        return name, {"metric": metric, "target": target, **window("metrics")}
    if name == "search_logs":
        return name, {
            "service": rng.choice(SERVICES),
            "level": rng.choice(["info", "warn", "error"]),
            "contains": rng.choice(TEXTS),
            **window("logs"),
        }
    if name == "find_traces":
        return name, {
            "service": rng.choice(SERVICES),
            "min_seconds": rng.choice([0, 0, 0.05, 0.5, 1, 2]),
            "errors_only": rng.random() < 0.3,
            **window("traces"),
        }
    return name, window("changes")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshots", nargs="+", type=Path)
    parser.add_argument("--questions", type=int, default=300)
    parser.add_argument("--show", type=int, default=3, help="differences to print")
    arguments = parser.parse_args()
    live = LiveSource()
    for path in arguments.snapshots:
        snapshot = Snapshot(path)
        replayed = Investigation(snapshot, snapshot.anchor, snapshot.as_of)
        asked = Investigation(live, snapshot.anchor, snapshot.as_of)
        latest = int((snapshot.as_of - snapshot.anchor).total_seconds() // 60)
        rng = random.Random(0)
        counts, same, shown, refused = (
            collections.Counter(),
            collections.Counter(),
            0,
            0,
        )
        for _ in range(arguments.questions):
            name, call = question(rng, latest - 1)
            counts[name] += 1
            expected = tools.run(asked, name, call).text
            answer = tools.run(replayed, name, call)
            # Then open a request that answer showed, as the agent would
            shown_ids = re.findall(r"trace ([0-9a-f]{32})", expected)
            if shown_ids:
                opened = {"trace_id": rng.choice(shown_ids)}
                counts["get_trace"] += 1
                same["get_trace"] += (
                    tools.run(asked, "get_trace", opened).text
                    == tools.run(replayed, "get_trace", opened).text
                )
            refused += answer.error
            if answer.text == expected:
                same[name] += 1
            elif shown < arguments.show:
                shown += 1
                print(f"--- {path.name} {name} {json.dumps(call)}")
                lines = difflib.unified_diff(
                    expected.splitlines(), answer.text.splitlines(), "live", "snapshot"
                )
                print("\n".join(line[:220] for line in list(lines)[:16]))
        print(
            json.dumps(
                {
                    "snapshot": path.name,
                    "same": sum(same.values()),
                    "questions": sum(counts.values()),
                    "refused": refused,
                    "by_tool": {
                        name: f"{same[name]}/{counts[name]}" for name in counts
                    },
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
