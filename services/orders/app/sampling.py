"""Response sampling: keeps a copy of a share of the lists customers were shown,
for offline checks of what the shop displayed.

The share is the runtime setting response_sample_rate (0 by default: off).
Wrong on purpose, for fault F03 (a memory leak), in two ways:

- Each sample waits in memory for a batch job to collect it and empty the
  buffer. That job doesn't exist, so the buffer only grows, until the
  container's memory limit gets the process killed.
- Before sampling, every list request checks that this response isn't one
  already kept, by fingerprinting every kept sample again (nothing stores the
  fingerprints). The record includes its own time, so a match never happens,
  and the check gets slower with every sample: requests slow down as memory
  climbs, the way a real leak drags a service down before it dies.

The fix: a bounded buffer with its collector, and fingerprints computed once.
"""

import hashlib
import json
import random
import time

from pydantic import BaseModel

from app import internal

# Never emptied: see above
_samples: list[dict] = []


def _fingerprint(record: dict) -> str:
    return hashlib.sha1(json.dumps(record, sort_keys=True).encode()).hexdigest()


def keep(path: str, items: list[BaseModel]) -> None:
    """Keep a copy of this response, if it falls in the sampled share and
    isn't kept already."""
    rate = internal.current.get("response_sample_rate", 0.0)
    if not rate:
        return
    record = {
        "path": path,
        "at": time.time(),
        "items": [item.model_dump(mode="json") for item in items],
    }
    fingerprint = _fingerprint(record)
    if any(_fingerprint(sample) == fingerprint for sample in _samples):
        return
    if random.random() < rate:
        _samples.append(record)


def kept() -> int:
    return len(_samples)
