"""Traces turned into what a person reads off a trace view (D67).

`tree()` lays one request out step by step. `breakdown()` answers "where did
the time go?" over one or more requests, by each step's self time: its own
duration minus the time its child steps were running. A request that waits
2.4 s on the bank shows 2.4 s on payments' call to the bank, not 2.4 s on
every step above it as well.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.source import Span


def tree(spans: list[Span]) -> list[tuple[int, Span]]:
    """Every step with its depth, each followed by its own steps, in the order they started."""
    children = _children(spans)
    ordered: list[tuple[int, Span]] = []

    def visit(span: Span, depth: int) -> None:
        ordered.append((depth, span))
        for child in children[span.span_id]:
            visit(child, depth + 1)

    for root in _roots(spans):
        visit(root, 0)
    return ordered


@dataclass(frozen=True)
class Step:
    service: str
    name: str
    count: int
    errors: int
    self_seconds: float  # summed over every occurrence
    longest: float  # the longest single occurrence, in seconds
    share: float  # of all the requests' time


def breakdown(traces: list[list[Span]]) -> list[Step]:
    """Kinds of step, most self time first."""
    total = sum(root.duration for spans in traces for root in _roots(spans))
    steps: dict[tuple[str, str], list[tuple[Span, float]]] = defaultdict(list)
    for spans in traces:
        children = _children(spans)
        for span in spans:
            steps[span.service, span.name].append(
                (span, _self_seconds(span, children[span.span_id]))
            )
    result = [
        Step(
            service=service,
            name=name,
            count=len(occurrences),
            errors=sum(1 for span, _ in occurrences if span.error),
            self_seconds=sum(own for _, own in occurrences),
            longest=max(span.duration for span, _ in occurrences),
            share=sum(own for _, own in occurrences) / total if total else 0.0,
        )
        for (service, name), occurrences in steps.items()
    ]
    return sorted(
        result, key=lambda step: (-step.self_seconds, step.service, step.name)
    )


def _children(spans: list[Span]) -> dict[str, list[Span]]:
    children: dict[str, list[Span]] = defaultdict(list)
    for span in sorted(spans, key=lambda span: (span.start, span.span_id)):
        children[span.parent_id].append(span)
    return children


def _roots(spans: list[Span]) -> list[Span]:
    # A step whose parent isn't in the trace counts as a start: the parent may
    # be hidden (the bank's own steps) or not have arrived
    known = {span.span_id for span in spans}
    return sorted(
        (span for span in spans if span.parent_id not in known),
        key=lambda span: (span.start, span.span_id),
    )


def _self_seconds(span: Span, children: list[Span]) -> float:
    """The span's duration minus the time at least one child was running.
    Children that overlap (calls made in parallel) count once."""
    end = span.start + timedelta(seconds=span.duration)
    covered = 0.0
    reach: datetime = span.start
    for child in sorted(children, key=lambda child: child.start):
        start = max(child.start, reach)
        stop = min(child.start + timedelta(seconds=child.duration), end)
        if stop > start:
            covered += (stop - start).total_seconds()
            reach = stop
    # Never below 0: each child's time is cut off at the end of its parent
    return span.duration - covered
