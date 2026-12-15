"""Summaries written out as the text the model reads.

Every time is UTC, followed by how long before (-) or after (+) the alert's
start it was, e.g. "09:31:15 (+1:15)": the model can see the order of events
without doing date arithmetic. Values carry their unit, in the size a person
would use (ms under a second, MB for memory, % for ratios).
"""

from datetime import datetime

from app.logs import Pattern
from app.metrics import Metric, Summary
from app.source import ChangeRecord, Span, TraceMatch
from app.traces import Step

# How much of a log message or a SQL statement is shown
MESSAGE_CHARS = 500


def at(time: datetime, anchor: datetime) -> str:
    seconds = round((time - anchor).total_seconds())
    sign = "-" if seconds < 0 else "+"
    minutes, rest = divmod(abs(seconds), 60)
    return f"{time:%H:%M:%S} ({sign}{minutes}:{rest:02d})"


def value(number: float, unit: str) -> str:
    if unit == "seconds":
        if abs(number) < 1:
            return (
                f"{number * 1000:.1f} ms"
                if abs(number) < 0.01
                else f"{number * 1000:.0f} ms"
            )
        return f"{number:.2f} s"
    if unit == "ratio":
        return f"{number * 100:.1f}%"
    if unit == "bytes":
        return (
            f"{number / 1e6:.0f} MB"
            if abs(number) >= 10e6
            else f"{number / 1e6:.1f} MB"
        )
    if unit == "cores":
        return f"{number:.2f} cores"
    return f"{_plain(number)} {unit}"


def _plain(number: float) -> str:
    if abs(number) >= 1000:
        return f"{number:,.0f}"
    return f"{number:.3g}"


def metric(
    definition: Metric,
    target: str,
    summaries: list[Summary],
    start: datetime,
    end: datetime,
    anchor: datetime,
) -> str:
    head = (
        f"{definition.name} of {target}: {definition.description} "
        f"({at(start, anchor)} to {at(end, anchor)}, alert at {anchor:%H:%M:%S} UTC)"
    )
    if not summaries:
        return head + "\nNo data in this window."
    lines = [head]

    def show(number: float) -> str:
        return value(number, definition.unit)

    for summary in summaries:
        name = ", ".join(
            f"{key}={label}" for key, label in sorted(summary.labels.items())
        )
        lines.append(
            f"- {name + ': ' if name else ''}typical {show(summary.typical)}, "
            f"low {show(summary.low[1])} at {at(summary.low[0], anchor)}, "
            f"high {show(summary.high[1])} at {at(summary.high[0], anchor)}, "
            f"latest {show(summary.latest)}"
        )
        if summary.change:
            lines.append(
                f"  changed at {at(summary.change.at, anchor)}: "
                f"{show(summary.change.before)} -> {show(summary.change.after)}"
            )
        else:
            lines.append("  no clear change in level")
        if (summary.first - start).total_seconds() > 60:
            lines.append(f"  no data before {at(summary.first, anchor)}")
        if (end - summary.last).total_seconds() > 60:
            lines.append(f"  no data after {at(summary.last, anchor)}")
    return "\n".join(lines)


def logs(
    service: str,
    level: str,
    contains: str,
    patterns: list[Pattern],
    fetched: int,
    total: int,
    start: datetime,
    end: datetime,
    anchor: datetime,
    most: int,
) -> str:
    searched = f", holding '{contains}'" if contains else ""
    head = f"{service} logs, {level} and worse{searched}, {at(start, anchor)} to {at(end, anchor)}: "
    if not total:
        return head + "no lines."
    if fetched < total:
        head += (
            f"{total} lines; {fetched} of them fetched, spread over the window, so the "
            f"counts below are within those {fetched}. "
        )
    else:
        head += f"{total} lines. "
    head += f"{len(patterns)} pattern{'s' if len(patterns) != 1 else ''}"
    head += f", the first {most} shown:" if len(patterns) > most else ":"
    lines = [head]
    for number, pattern in enumerate(patterns[:most], start=1):
        example = pattern.example
        lines.append(
            f"{number}. {pattern.count}x {pattern.level}, from {pattern.logger or '?'}, "
            f"{at(pattern.first, anchor)} to {at(pattern.last, anchor)}"
        )
        lines.append(f"   latest: {_cut(example.message)}")
        if example.exception_type:
            lines.append(
                f"   exception: {example.exception_type}: {_cut(example.exception_message)}"
            )
        if example.stack:
            frames = [frame.strip() for frame in example.stack.splitlines()[1:]]
            if frames:
                lines.append("   thrown " + " | ".join(frames))
        lines.append(
            f"   version {example.version or '?'}"
            + (f", trace {example.trace_id}" if example.trace_id else "")
        )
    return "\n".join(lines)


def changes(
    records: list[ChangeRecord], start: datetime, end: datetime, anchor: datetime
) -> str:
    head = f"Changes {at(start, anchor)} to {at(end, anchor)}"
    if not records:
        return head + ": none."
    lines = [head + ":"]
    for record in records:
        details = record.details
        if record.kind == "deploy":
            settings = "; ".join(
                f"{name}: {change['from']} -> {change['to']}"
                for name, change in sorted(details.get("changes", {}).items())
            )
            line = (
                f"- {at(record.time, anchor)} {record.service} deploy "
                f"{details.get('previous_version', '?')} -> {details.get('version', '?')} "
                f'by {details.get("author", "?")}: "{details.get("message", "")}"; '
                f"settings {settings or 'none'}; {details.get('result', '?')}"
            )
            if details.get("rolled_back"):
                line += ", rolled back"
            if details.get("problems"):
                line += f" ({'; '.join(details['problems'])})"
        elif record.kind == "exit":
            line = f"- {at(record.time, anchor)} {record.service} container exited, code {details.get('exit_code', '?')}"
        elif record.kind == "oom":
            line = f"- {at(record.time, anchor)} {record.service} container killed for running out of memory"
        else:
            line = f"- {at(record.time, anchor)} {record.service} container started (restarts so far: {details.get('restart_count', 0)})"
        lines.append(line)
    return "\n".join(lines)


def traces(
    service: str,
    matches: list[TraceMatch],
    steps: list[Step],
    opened: int,
    limit: int,
    start: datetime,
    end: datetime,
    anchor: datetime,
    most: int,
) -> str:
    head = f"Requests {service} handled, {at(start, anchor)} to {at(end, anchor)}: "
    if not matches:
        return head + "none matched."
    if len(matches) >= limit:
        head += f"{len(matches)} found (the search stops at {limit}, so there may be more); slowest of those first:"
    else:
        head += f"{len(matches)} found, slowest first:"
    lines = [head]
    for match in matches[:most]:
        lines.append(
            f"- {at(match.start, anchor)} {_seconds(match.duration)} {match.span}"
            f"{' FAILED' if match.error else ''} (entered at {match.root}) trace {match.trace_id}"
        )
    if steps:
        lines.append(
            f"Where the time went in the {opened} slowest (each step's own time, without the steps it waited on):"
        )
        for step in steps[:most]:
            failed = f", {step.errors} failed" if step.errors else ""
            lines.append(
                f"- {step.service}: {step.name}: {step.share:.0%} of the time, "
                f"{step.count}x, longest {_seconds(step.longest)}{failed}"
            )
    return "\n".join(lines)


def trace(trace_id: str, ordered: list[tuple[int, Span]], anchor: datetime) -> str:
    if not ordered:
        return f"Trace {trace_id}: not found (it may be older than two days, or not yet stored)."
    lines = [f"Trace {trace_id}, each step indented under the step that made it:"]
    for depth, span in ordered:
        attributes = span.attributes
        name = span.name
        if "server.address" in attributes and name.split()[0] == name:
            # A call's name is only the method ("POST"); say what it called
            name += f" -> {attributes['server.address']}"
        details = [
            f"{key.split('.')[-1]} {attributes[key]}"
            for key in ("http.route", "http.response.status_code", "db.name")
            if key in attributes
        ]
        line = f"{'  ' * depth}{span.service}: {name}, {_seconds(span.duration)} at {at(span.start, anchor)}"
        if details:
            line += f" [{', '.join(details)}]"
        if span.error:
            line += f" FAILED: {_cut(span.error)}"
        lines.append(line)
        if "db.statement" in attributes:
            lines.append(f"{'  ' * depth}  sql: {attributes['db.statement']}")
    return "\n".join(lines)


def _seconds(seconds: float) -> str:
    return value(seconds, "seconds")


def _cut(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MESSAGE_CHARS else text[:MESSAGE_CHARS] + " [...]"
