"""The root-cause report: what every investigation ends with (PROJECT.md Appendix B).

One model is both the schema the model must fill (submit_report, strict, D71)
and the check our own code runs on what comes back, so the two can't drift.

Owners and failure modes are fixed lists, so the scorer (Phase 5) compares
them without a model. The failure modes are about 20 drawn from SRE
practice, though only 10 are ever injected: listing only those 10 would make
the benchmark multiple choice (PROJECT.md 6.6).
"""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

# The names the agent sees in its tools and the service map; "bank-api" is
# the outside bank
Owner = Literal[
    "gateway",
    "orders",
    "payments",
    "orders-db",
    "payments-db",
    "postgres",
    "redis",
    "bank-api",
    "infrastructure",
    "unknown",
]

FailureMode = Literal[
    "slow_query",
    "lock_contention",
    "pool_exhaustion",
    "connection_refused",
    "memory_leak",
    "gc_pressure",
    "cpu_saturation",
    "thread_starvation",
    "disk_full",
    "dependency_latency",
    "dependency_errors",
    "cache_unavailable",
    "bad_config",
    "code_bug",
    "network_partition",
    "dns_failure",
    "certificate_expired",
    "rate_limited",
    "traffic_spike",
    "clock_skew",
    "other",
]


class _Strict(BaseModel):
    # No field the schema doesn't name: strict tool use requires it, and a
    # misspelt field must fail, not vanish
    model_config = ConfigDict(extra="forbid")


class TimeRange(_Strict):
    start: str = Field(description="UTC time, HH:MM:SS")
    end: str = Field(description="UTC time, HH:MM:SS")


class Evidence(_Strict):
    kind: Literal["metric", "log", "trace", "change"]
    source: str = Field(
        description="Which signal, e.g. 'payments latency_p95' or 'orders logs'"
    )
    observation: str = Field(description="What it showed, with numbers and times")
    time_range: TimeRange


class RuledOut(_Strict):
    hypothesis: str
    reason: str = Field(description="The evidence that rules it out")


class TimelineEntry(_Strict):
    time: str = Field(description="UTC time, HH:MM:SS")
    event: str


class RootCause(_Strict):
    owner: Owner = Field(description="The component where the cause is")
    failure_mode: FailureMode
    description: str = Field(
        description="What went wrong and how it caused the symptoms; for 'other', name the failure mode"
    )


class Report(_Strict):
    status: Literal["identified", "inconclusive", "no_incident", "transient"] = Field(
        description=(
            "identified: a cause is shown by the evidence. inconclusive: the evidence "
            "doesn't settle it. no_incident: nothing is wrong. transient: something was "
            "wrong and has already recovered by itself"
        )
    )
    root_cause: RootCause = Field(
        description="When status is not 'identified', your best lead, or owner 'unknown' and failure mode 'other'"
    )
    confidence: Literal["high", "medium", "low"]
    evidence: list[Evidence]
    ruled_out: list[RuledOut]
    timeline: list[TimelineEntry]
    recommended_actions: list[str] = Field(
        description="Steps for a person to take; never carried out automatically"
    )
    stakeholder_summary: str = Field(
        description="Two or three sentences for someone who isn't an engineer"
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        # What a schema can't say: an identified cause needs an owner and evidence
        if self.status == "identified":
            if self.root_cause.owner == "unknown":
                raise ValueError(
                    "an identified root cause needs an owner other than 'unknown'"
                )
            if not self.evidence:
                raise ValueError(
                    "an identified root cause needs at least one piece of evidence"
                )
        return self


def schema() -> dict:
    """The JSON schema for submit_report's input."""
    return Report.model_json_schema()
