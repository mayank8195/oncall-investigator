"""An old code path that logs a deprecation warning: harmless noise on purpose,
for misleading signal R1.

Python 3.12 deprecated datetime.utcnow(). Code that still calls it gets
Python's own DeprecationWarning, and real services log lines like it for
months before anyone removes the call. Python normally shows each warning once
per place in the code; this module asks for every time, and sends warnings to
the log (logging.captureWarnings), so each call is one WARNING line from the
logger py.warnings, tied to the request's trace.

The runtime setting legacy_path_rate is the share of product lists that take
the old path (0 by default: none). In a real service that share would be the
traffic from old clients; the load generator always sends the same traffic, so
a setting stands in for it. The call is fast and changes nothing in the reply.

Python prints the calling line under each warning, so that line must stay
plain: a comment on it would show in every log line (ruff's objection to the
call is turned off for this file in pyproject.toml instead).
"""

import logging
import random
import warnings
from datetime import datetime

from app import internal

logging.captureWarnings(True)
warnings.filterwarnings("always", category=DeprecationWarning, module=r"app\.legacy")


def touch() -> None:
    """Take the old path on the configured share of calls."""
    rate = internal.current.get("legacy_path_rate", 0.0)
    if rate and random.random() < rate:
        datetime.utcnow()
