"""Structured JSON logging with PII redaction."""
import json
import logging
import re
import sys
from datetime import datetime, timezone

from . import config

_PHONE = re.compile(r"(?:\+?88)?01[3-9]\d{8}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_NID = re.compile(r"\b\d{10,17}\b")


def redact(value):
    """Redact phone numbers, e-mails and long ID-like numbers from strings (recursively)."""
    if isinstance(value, str):
        value = _EMAIL.sub("[email]", value)
        value = _PHONE.sub("[phone]", value)
        return _NID.sub("[id]", value)
    if isinstance(value, dict):
        return {k: (redact(v) if k != "text" else redact_text(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


def redact_text(value):
    """Citizen free text never goes to logs: keep only its length."""
    if value is None:
        return None
    return f"[text redacted, {len(str(value))} chars]"


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        extra = getattr(record, "extra_fields", None)
        if extra:
            payload.update(redact(extra))
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging():
    root = logging.getLogger()
    if getattr(root, "_wc_configured", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]
    root.setLevel(config.LOG_LEVEL)
    logging.getLogger("uvicorn.access").setLevel("WARNING")
    root._wc_configured = True


def log_event(logger, msg, level=logging.INFO, **fields):
    logger.log(level, msg, extra={"extra_fields": fields})
