import json
import os
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_LOG_PATH = "logs/refund-agent.jsonl"


def log_event(event: str, request_id: str, **fields) -> None:
    path = Path(os.environ.get("REFUND_LOG_PATH", DEFAULT_LOG_PATH))
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": event,
        "request_id": request_id,
        **fields,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
