"""Structured JSON logging and secret-redaction helpers (Clauses #34, #35, #88)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
import re
from typing import Any

_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|apikey|api_key|access_token|refresh_token|authorization)\s*([:=])\s*([^\s,;\"']+)"
)
_SUPABASE_KEY_RE = re.compile(r"\bsb_(?:secret|publishable)_[A-Za-z0-9_-]+\b")


def redact_sensitive_text(value: str) -> str:
    """Scrub Bearer tokens, API keys, and credential patterns from log strings."""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", str(value or ""))
    cleaned = _KV_SECRET_RE.sub(r"\1\2[REDACTED]", cleaned)
    return _SUPABASE_KEY_RE.sub("[REDACTED_KEY]", cleaned)


def redact_user_id(user_id: str | None) -> str:
    """Return a stable non-PII operator reference suitable for structured logs."""
    if not user_id:
        return "anonymous"
    if user_id == "offline:operator":
        return "offline:operator"
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:12]
    return f"op:{digest}"


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line UTC JSON objects with scrubbed secrets."""

    _EXTRA_FIELDS = (
        "request_id", "user_id", "run_id", "method", "path", "status", "latency_ms", "error_type", "error_function",
        "entry_id", "outcome", "event", "view",
    )

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_sensitive_text(record.getMessage()),
        }
        for field in self._EXTRA_FIELDS:
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = redact_sensitive_text(val) if isinstance(val, str) else val
        if record.exc_info:
            payload["exc"] = redact_sensitive_text(self.formatException(record.exc_info))
        return json.dumps(payload, separators=(",", ":"))


def configure_structured_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure the Pusher application logger with JSON output."""
    logger = logging.getLogger("pusher.api")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger
