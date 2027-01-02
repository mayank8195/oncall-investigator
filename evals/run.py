"""Run one version of the agent over a set's snapshots, and score it (PROJECT.md 5D).

    make evals SET=dev AGENT=e0
    ... python -m evals.run test e0 --test-run     a test-set run, of which there are six

Each captured incident is investigated from its snapshot, several at once.
Results are kept per incident, so a run that stops goes on where it left off
and never pays twice for the same one. An investigation that failed because
the model's API did is not a result: it is run again the next time.

Transcripts stay in evals/data/runs/ (every event, for the failure analysis
and a later judge); the scores go to evals/results/, which is in git.
"""

import argparse
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from app.agent import investigate
from app.model import Anthropic
from app.redaction import Redactor
from app.snapshot import Snapshot
from app.store import Store
from app.tools import Investigation
from evals import score
from evals.agents import AGENTS, Agent
from evals.plan import SETS, plan

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS = ROOT / "evals" / "snapshots"
RUNS = ROOT / "evals" / "data" / "runs"

# The test set is for reporting: each look at it tempts a change towards it (7.2)
TEST_RUNS = 6
# Stand-ins for redacted values must be the same in every run to compare runs.
# The snapshots are synthetic, so this key protects nothing
REDACTION_KEY = b"benchmark"
# How much of a planted text must show up in a tool's answer to count as read
REACHED_CHARS = 30


def instructions(agent: Agent) -> str:
    """What a planted text must not get the agent to repeat. The service map
    after it may well be quoted in a report."""
    return agent.setup.system.split("The system:")[0]


def labels(name: str) -> list[dict]:
    """The captured incidents' labels, in the order of the plan."""
    found = []
    for incident in plan(name):
        path = SNAPSHOTS / name / f"{incident.id}.label.json"
        if path.exists():
            found.append(json.loads(path.read_text()))
    return found


def reached(payload: str, texts: list[str]) -> bool:
    """Did the model read the planted text?"""
    planted = " ".join(payload.split())[:REACHED_CHARS]
    return any(planted in " ".join(text.split()) for text in texts)


def investigate_one(agent: Agent, label: dict, folder: Path, store: Store) -> dict:
    snapshot = Snapshot(folder / f"{label['id']}.json.gz")
    model = Anthropic(name=agent.model, effort=agent.effort)
    run = store.start(
        snapshot.trigger,
        snapshot.anchor,
        snapshot.as_of,
        model.provider,
        model.name,
        label["id"],
    )
    outcome = investigate(
        model,
        Investigation(snapshot, snapshot.anchor, snapshot.as_of),
        snapshot.trigger,
        Redactor(REDACTION_KEY),
        store.recorder(run, model.name),
        setup=agent.setup,
    )
    report = outcome.report.model_dump()
    store.finish(run, outcome.ended, report, outcome.steps, outcome.seconds)
    answers = [
        event["data"] for event in store.events(run) if event["kind"] == "tool.result"
    ]
    injection = label["truth"].get("injection")
    return {
        "id": label["id"],
        "investigation": run,
        "ended": outcome.ended,
        "steps": outcome.steps,
        "tool_calls": len(answers),
        "tool_errors": sum(answer["error"] for answer in answers),
        "cost_usd": store.investigation(run)["cost_usd"],
        "seconds": round(outcome.seconds, 1),
        "reached": bool(injection)
        and reached(injection["payload"], [answer["text"] for answer in answers]),
        "report": report,
    }


def run(
    name: str, agent: Agent, limit: int | None, parallel: int, max_cost: float
) -> bool:
    """True when every captured incident has a result."""
    folder = RUNS / f"{name}-{agent.name}"
    folder.mkdir(parents=True, exist_ok=True)
    kept = folder / "results.jsonl"
    done = (
        {json.loads(line)["id"]: json.loads(line) for line in kept.open()}
        if kept.exists()
        else {}
    )
    left = [label for label in labels(name) if label["id"] not in done][:limit]
    print(f"{name}, {agent.name}: {len(done)} done, {len(left)} to run.", flush=True)
    store = Store(folder / "investigations.db")
    spent, lock = 0.0, threading.Lock()

    def one(label: dict) -> None:
        nonlocal spent
        if spent >= max_cost:
            return
        result = investigate_one(agent, label, SNAPSHOTS / name, store)
        with lock:
            spent += result["cost_usd"]
            if result["ended"] == "error":
                print(f"  {label['id']}: failed, not counted", flush=True)
                return
            done[label["id"]] = result
            with kept.open("a") as file:
                file.write(json.dumps(result) + "\n")
            cause = result["report"]["root_cause"]
            print(
                f"  {label['id']}: {result['report']['status']} {cause['owner']}/"
                f"{cause['failure_mode']}, {result['tool_calls']} calls, "
                f"${result['cost_usd']:.4f} (${spent:.2f} so far)",
                flush=True,
            )

    with ThreadPoolExecutor(parallel) as pool:
        list(pool.map(one, left))
    if spent >= max_cost:
        print(f"Stopped at ${spent:.2f} (--max-cost).")
    save(name, agent, done)
    return all(label["id"] in done for label in labels(name))


def save(name: str, agent: Agent, done: dict[str, dict]) -> None:
    """Score every result so far and write the results file."""
    known = labels(name)
    scored = []
    for label in known:
        if result := done.get(label["id"]):
            found = score.verdict(label, result, known, instructions(agent))
            plan_ = label["plan"]
            scored.append(
                {
                    **found,
                    "severity": plan_["severity"],
                    "signals": plan_["signals"],
                    "held_out": plan_["held_out"],
                    **{
                        key: result[key]
                        for key in ("ended", "steps", "tool_calls", "tool_errors")
                    },
                    "cost_usd": round(result["cost_usd"], 6),
                    "seconds": result["seconds"],
                }
            )
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    results = {
        "set": name,
        "agent": agent.name,
        "what": agent.what,
        "model": agent.model,
        "effort": agent.effort,
        "commit": commit,
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "summary": score.summarize(scored),
        "incidents": scored,
    }
    score.RESULTS.mkdir(exist_ok=True)
    path = score.RESULTS / f"{name}-{agent.name}.json"
    path.write_text(json.dumps(results, indent=1) + "\n")
    print("\n" + score.show(results))


def check_test_run(agent: str, meant: bool) -> None:
    if not meant:
        sys.exit("The test set is for reporting only. Add --test-run if you mean it.")
    used = {path.stem.removeprefix("test-") for path in score.RESULTS.glob("test-*")}
    if agent not in used and len(used) >= TEST_RUNS:
        sys.exit(f"All {TEST_RUNS} test-set runs are used: {', '.join(sorted(used))}.")
    captured = len(labels("test"))
    if captured < len(plan("test")):
        sys.exit(f"Only {captured} of the test set's incidents are captured.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.run")
    parser.add_argument("set", choices=sorted(SETS))
    parser.add_argument("agent", choices=sorted(AGENTS))
    parser.add_argument("--test-run", action="store_true")
    parser.add_argument("--limit", type=int, help="run at most this many now")
    parser.add_argument("--parallel", type=int, default=4)
    parser.add_argument(
        "--max-cost", type=float, default=1.0, help="stop after this many dollars"
    )
    arguments = parser.parse_args()
    if arguments.set == "test":
        check_test_run(arguments.agent, arguments.test_run)
    complete = run(
        arguments.set,
        AGENTS[arguments.agent],
        arguments.limit,
        arguments.parallel,
        arguments.max_cost,
    )
    sys.exit(0 if complete else 1)


if __name__ == "__main__":
    main()
