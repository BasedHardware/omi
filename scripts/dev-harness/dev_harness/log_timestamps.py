"""Opt-in wall-clock prefix on harness service logs.

The backend's text log format has no time (Cloud Logging stamps records in
production), so a local run cannot say how long a step took. With
``OMI_HARNESS_LOG_TIMESTAMPS=1`` every backend log record and every harness
line starts with the UTC time, to the millisecond:

    02:10:22.899Z INFO utils.conversations.v3...: ...

Off (the default) nothing changes.
"""

from __future__ import annotations

import logging
import os
import re
import time

ENV = "OMI_HARNESS_LOG_TIMESTAMPS"


def enabled() -> bool:
    return os.environ.get(ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def now() -> str:
    wall = time.time()
    return time.strftime("%H:%M:%S", time.gmtime(wall)) + f".{int(wall * 1000) % 1000:03d}Z"


def line(text: str) -> str:
    """A harness-printed line, stamped when the switch is on."""
    return f"{now()} {text}" if enabled() else text


class _Stamped(logging.Formatter):
    def __init__(self, inner: logging.Formatter | None) -> None:
        super().__init__()
        self._inner = inner or logging.Formatter(logging.BASIC_FORMAT)

    def format(self, record: logging.LogRecord) -> str:
        wall = record.created
        stamp = time.strftime("%H:%M:%S", time.gmtime(wall)) + f".{int(wall * 1000) % 1000:03d}Z"
        return f"{stamp} {self._inner.format(record)}"


def install() -> bool:
    """Stamp the records of the handlers the backend already configured. Call after importing the app."""
    if not enabled():
        return False
    for handler in logging.getLogger().handlers:
        if not isinstance(handler.formatter, _Stamped):
            handler.setFormatter(_Stamped(handler.formatter))
    return True


# Share links carry their capability token as the path segment after /shared/
# (GET /v2/messages/shared/{token}, GET /v1/action-items/shared/{token}); either alone reads the content.
_SHARED_TOKEN = re.compile(r"(/shared/)[^/?]+")


def redact_target(target: str) -> str:
    """A request target safe to log: no query string, no share-link token."""
    path, has_query, _query = target.partition("?")
    path = _SHARED_TOKEN.sub(r"\1[redacted]", path)
    return f"{path}?[redacted]" if has_query else path


class _RedactQuery(logging.Filter):
    """Redact a uvicorn request line's target: query strings and share-link tokens can be secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (args[0], args[1], redact_target(args[2]), args[3], args[4])
        return True


def keep_request_lines() -> int:
    """Turn uvicorn's request lines back on in a harness backend. Call after importing the app.

    Production's entrypoint switches them off (``configure_logging(access_policy='platform')`` in
    ``backend/main.py``) because its load balancer records every request. A local stack has no load
    balancer, so ``backend.log`` had no record of any HTTP answer: an End refused with 429 looked the
    same as one that never answered. Health-probe 200s stay hidden, as the backend's filter does
    whenever request lines are on. Returns how many filters were switched.
    """
    from omi_logging import AccessFilter  # the backend's module; importable wherever the app is

    access = logging.getLogger("uvicorn.access")
    # Redact first, so no request line written from here on carries a query string.
    if not any(isinstance(f, _RedactQuery) for f in access.filters):
        access.filters.insert(0, _RedactQuery())
    switched = 0
    for log_filter in access.filters:
        if isinstance(log_filter, AccessFilter) and log_filter.off:
            log_filter.off = False
            switched += 1
    return switched
