"""Settings, read once from environment variables when the investigator starts.

The defaults suit a run on the Mac against the published ports.
"""

import os
import secrets
from pathlib import Path

PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:9090")
LOKI_URL = os.environ.get("LOKI_URL", "http://127.0.0.1:3100")
TEMPO_URL = os.environ.get("TEMPO_URL", "http://127.0.0.1:3200")

# The change feed written by changefeed/deploy.py and changefeed/watcher.py
CHANGES_FILE = Path(
    os.environ.get(
        "CHANGES_FILE",
        Path(__file__).resolve().parents[2] / "changefeed" / "data" / "changes.jsonl",
    )
)

# The longest one query to a backend may take, in seconds. Tools are
# time-bounded so a slow backend can't stall an investigation, and a heavy
# query is cut off before it loads the backend (client constraint 3)
QUERY_TIMEOUT_SECONDS = float(os.environ.get("QUERY_TIMEOUT_SECONDS", "10"))

# The model and how hard it thinks (D35, D68)
MODEL = os.environ.get("MODEL", "claude-haiku-5-5")
EFFORT = os.environ.get("EFFORT", "medium")

# The secret behind redaction's stand-ins (D76). Without one, a random key
# for this run: stand-ins stay consistent within an investigation, which is
# what the agent needs, but differ between runs
REDACTION_KEY = os.environ.get("REDACTION_KEY") or secrets.token_hex(32)

# Where to save the model's raw responses, for tests to replay (D74); unset: not saved
RECORD_RESPONSES = os.environ.get("RECORD_RESPONSES", "")

# Where investigations, their events and their costs are kept (app/store.py)
INVESTIGATIONS_DB = Path(
    os.environ.get(
        "INVESTIGATIONS_DB",
        Path(__file__).resolve().parents[1] / "data" / "investigations.db",
    )
)

# How many investigations may run at once, and the most to spend on model
# calls in one day (UTC): past it, alerts start no investigation (app/api.py)
PARALLEL_INVESTIGATIONS = int(os.environ.get("PARALLEL_INVESTIGATIONS", "2"))
DAILY_BUDGET_USD = float(os.environ.get("DAILY_BUDGET_USD", "0.25"))
