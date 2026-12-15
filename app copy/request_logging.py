from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re
import uuid
from typing import Any


REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
request_id_context: ContextVar[str | None] = ContextVar(
    "sigatacloban_request_id",
    default=None,
)


def request_id_for(incoming: str | None) -> str:
    if incoming and REQUEST_ID_PATTERN.fullmatch(incoming):
        return incoming
    return uuid.uuid4().hex


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        timestamp = (
            datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        entry: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None)
            or request_id_context.get(),
        }
        for field in ("method", "path", "status_code", "duration_ms"):
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, separators=(",", ":"), ensure_ascii=True)


request_logger = logging.getLogger("sigatacloban.request")
request_logger.setLevel(logging.INFO)
request_logger.propagate = False
if not any(getattr(handler, "_sigatacloban_json", False) for handler in request_logger.handlers):
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(JsonLogFormatter())
    stream_handler._sigatacloban_json = True
    request_logger.addHandler(stream_handler)
