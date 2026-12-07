"""Rebuild the product search index: a CPU-heavy batch job, run by app/jobs.py
in a child process of its own.

  python -m app.search_index

Pure CPU work for about half a minute (ROUNDS, measured in the container), no
database and no network: it splits product texts into three-letter pieces and
indexes them, as a search index rebuild would. It imports nothing from the
app, so the child stays small: it shares orders' 256 MB memory limit.

It lowers its own priority first (nice), as scheduled jobs commonly do. That
only decides who goes first on one core. With many cores the job and the web
server run side by side, and both draw on the container's 1-CPU allowance,
nice or not. At the steady load the server needs little CPU, so requests are
hardly slowed; when orders is already short of CPU (fault F09), the job takes
about half of it (measured: a 32 s run took 63 s).
"""

import os

DOCUMENTS = 2000
# How many times the whole index is built; sets how long the job runs
ROUNDS = 7500


def rebuild(rounds: int = ROUNDS) -> int:
    """Build the index rounds times; returns the number of distinct pieces."""
    index: dict[str, set[int]] = {}
    for round_number in range(rounds):
        index.clear()
        for document in range(DOCUMENTS):
            text = f"product {document} {document * 7919 % 10007} batch {round_number}"
            for start in range(len(text) - 2):
                index.setdefault(text[start : start + 3], set()).add(document)
    return len(index)


if __name__ == "__main__":
    os.nice(10)
    rebuild()
