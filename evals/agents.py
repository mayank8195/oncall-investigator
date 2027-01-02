"""The versions of the agent the benchmark compares (PROJECT.md 7.7, D90).

Each changes one thing from the baseline, so a difference in the results has
one cause. A version is never edited once it has a test-set result: a new
idea is a new version.
"""

from dataclasses import dataclass, field

from app import prompts, tools
from app.agent import Setup


@dataclass(frozen=True)
class Agent:
    name: str
    what: str  # what it is, in one line, for the results
    setup: Setup = field(default_factory=Setup)
    model: str = "claude-haiku-5-5"
    effort: str = "medium"


def _changed(text: str, *changes: tuple[str, str]) -> str:
    for old, new in changes:
        if text.count(old) != 1:
            # The prompt moved on: this version would silently be the baseline
            raise ValueError(f"the system prompt no longer holds: {old!r}")
        text = text.replace(old, new)
    return text


# Older components of the client write logs only; their deploys are on record
LOGS_ONLY = Setup(
    system=_changed(
        prompts.SYSTEM,
        (
            (
                "(list_changes), and where the failing or slow requests spend their time or "
                "fail (find_traces, get_trace)."
            ),
            (
                "(list_changes), and what each service logged while it lasted (search_logs). "
                "There are no metrics and no traces."
            ),
        ),
        ("evidence: metrics, logs, traces, changes.", "evidence: logs and changes."),
    ),
    tools=tuple(
        tool
        for tool in tools.TOOLS
        if tool.name in ("search_logs", "list_changes", "submit_report")
    ),
)

AGENTS = {
    agent.name: agent
    for agent in [
        Agent(
            "e0", "Baseline: Haiku 5.5 at medium effort, all tools, Phase 4's prompt"
        ),
        Agent("e4", "Logs and deploy history only: no metrics, no traces", LOGS_ONLY),
        Agent("e6", "Baseline at low effort", effort="low"),
    ]
}
