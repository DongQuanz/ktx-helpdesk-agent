"""Audit log JSONL: mỗi dòng một sự kiện. Số điện thoại và API key được che trước khi ghi."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path


def redact(text: str) -> str:
    text = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[api-key]", text)
    return re.sub(r"(?<!\d)(0\d{2})\d{4}(\d{3})(?!\d)", r"\1****\2", text)


def log(ctx, event: str, **fields) -> None:
    """event: message, classify, tool, guard, review, approval, reply..."""
    record = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
              "session": ctx.session_id, "event": event, **fields}
    path = Path(ctx.audit_file or Path(ctx.state_dir) / "audit.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(redact(json.dumps(record, ensure_ascii=False, default=str)) + "\n")
