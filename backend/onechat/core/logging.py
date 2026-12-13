"""JSON logs with request_id / tenant_id; secrets scrubbed by pattern as a last line of defence."""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"), "[redacted]"),          # Anthropic-style keys
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "[redacted]"),              # OpenAI / OpenRouter-style keys
    (re.compile(r"gsk_[A-Za-z0-9]{8,}"), "[redacted]"),                 # Groq-style keys
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[redacted]"),            # Google-style keys
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"), r"\1[redacted]"),
    (re.compile(r'(?i)((?:password|secret|api[_-]?key)"?\s*[:=]\s*"?)[^\s",}]+'), r"\1[redacted]"),
]


def scrub(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "level": record.levelname,
               "logger": record.name, "msg": scrub(record.getMessage())}
        for key in ("request_id", "tenant_id", "user_id", "job_id", "method", "route", "status", "ms"):
            if hasattr(record, key):
                out[key] = getattr(record, key)
        if record.exc_info:
            out["exc"] = scrub(self.formatException(record.exc_info))
        return json.dumps(out, ensure_ascii=False)


def configure_logging(settings) -> None:
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO if settings.is_production else logging.DEBUG)
    for noisy in ("httpx", "httpcore", "opensearch", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
