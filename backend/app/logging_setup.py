"""Structured JSON logging with a request ID on every line and secret redaction."""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_SENSITIVE_KEY = re.compile(r"pass(word)?|secret|token|authorization|jwt|cookie|hash", re.I)
_BEARER = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_JWT_LIKE = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_URL_CREDENTIALS = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)([^:/@\s]+):([^@\s]+)@")
REDACTED = "[REDACTED]"

_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


def redact_text(text: str) -> str:
    text = _BEARER.sub("Bearer " + REDACTED, text)
    text = _JWT_LIKE.sub(REDACTED, text)
    return _URL_CREDENTIALS.sub(r"\1\2:" + REDACTED + "@", text)


def redact_value(key: str, value: Any) -> Any:
    if _SENSITIVE_KEY.search(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(key, v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "request_id": request_id_var.get(),
        }
        for key, value in vars(record).items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = redact_value(key, value)
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = record.exc_info[0].__name__
        return json.dumps(payload, default=str)


# ADR 0604: Google's redirect carries the authorization code and state in its query
# string. The access log keeps the path and drops the query for that route.
_REDACTED_QUERY_PATHS = (
    "/connectors/google/callback",
    "/api/v1/auth/google/callback",
    "/connectors/jira/callback",
)


class _QueryRedaction(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(_without_query(a) for a in args)
        record.msg = _without_query(record.msg)
        return True


def _without_query(value: Any) -> Any:
    if isinstance(value, str):
        for path in _REDACTED_QUERY_PATHS:
            at = value.find(path + "?")
            while at != -1:
                end = at + len(path)
                stop = len(value)
                for sep in (" ", '"', "'"):
                    found = value.find(sep, end)
                    if found != -1:
                        stop = min(stop, found)
                value = value[:end] + "?[redacted]" + value[stop:]
                at = value.find(path + "?", end + len("?[redacted]"))
    return value


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)
    # Uvicorn's access log prints request lines only; it never includes headers.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _QueryRedaction) for f in access.filters):
        access.addFilter(_QueryRedaction())
    for name in ("httpx", "httpcore"):  # request lines would include token endpoints' bodies
        logging.getLogger(name).setLevel(logging.WARNING)
