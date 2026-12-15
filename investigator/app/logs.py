"""Log lines grouped into patterns: what a person does when scrolling through logs (D67).

Lines that differ only in their numbers, IDs and quoted values are one
pattern: "charge recorded: order_id=8133029 status=approved" and the same
with order 8133030 are one line repeated, not two facts. Each pattern keeps
its count, when it was first and last seen, and one full example.
"""

import re
from dataclasses import dataclass
from datetime import datetime

from app.source import LogLine

# Most severe first, as Loki names them
LEVELS = ["fatal", "critical", "error", "warn", "info", "debug", "trace", "unknown"]

# What varies from one line to the next, in the order it is replaced: quoted
# values first (they may hold digits), then long IDs, then decimals and
# numbers of four digits or more (order IDs, amounts, durations). Shorter
# whole numbers stay: "answered 500" and "answered 503" are different facts,
# and so are exit codes
_VARIABLE = [
    (re.compile(r"'[^']*'|\"[^\"]*\""), "<value>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}\b"), "<id>"),
    (re.compile(r"\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{12,}\b"), "<id>"),
    (re.compile(r"\d+\.\d+|\d{4,}"), "<n>"),
]


def template(message: str) -> str:
    for pattern, stand_in in _VARIABLE:
        message = pattern.sub(stand_in, message)
    return message


@dataclass(frozen=True)
class Pattern:
    level: str
    logger: str
    exception: str  # the exception's type, "" when none
    template: str
    count: int
    first: datetime
    last: datetime
    example: LogLine  # the most recent line of the pattern


def group(lines: list[LogLine]) -> list[Pattern]:
    """Patterns, most severe first, then most frequent."""
    groups: dict[tuple, list[LogLine]] = {}
    for line in lines:
        key = (line.level, line.logger, line.exception_type, template(line.message))
        groups.setdefault(key, []).append(line)
    patterns = [
        Pattern(
            level=level,
            logger=logger,
            exception=exception,
            template=text,
            count=len(members),
            first=min(line.time for line in members),
            last=max(line.time for line in members),
            example=max(members, key=lambda line: line.time),
        )
        for (level, logger, exception, text), members in groups.items()
    ]
    return sorted(
        patterns,
        key=lambda one: (_severity(one.level), -one.count, one.first, one.template),
    )


def _severity(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else len(LEVELS)
