"""Settings, read once from environment variables when the investigator starts.

The defaults suit a run on the Mac against the published ports.
"""

import os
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
