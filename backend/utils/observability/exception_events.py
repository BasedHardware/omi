"""Count logged ``event=<name> ... exception_type=<Type>`` lines by event and exception type (SCA-7910).

Most backend loops report a failed pass as one warning line, for example
``logger.error('event=batch_cleanup outcome=retry exception_type=%s', type(error).__name__)``.
A loop that fails the same way every pass for days writes the same line every few minutes and
moves no metric. ``omi_log_exception_events_total{event, exception_type}`` makes that line
countable, and the ``omi-error-loop-repeating`` alert fires when one pair appears in 11 of 12
five-minute buckets.

Counting happens in a wrapped ``logging`` record factory, so it sees every record the process
creates at WARNING or above, whichever logger or handler it goes to. Labels stay bounded:

- ``event`` comes only from the literal in the record's format string (``event=%s`` is skipped),
  so its values are the event names written in the code.
- ``exception_type`` is read from the formatted message and must be a Python identifier, at most
  ``MAX_LABEL_LENGTH`` characters.
- Each process keeps at most ``MAX_PAIRS`` distinct pairs; later new pairs count under
  ``OVERFLOW_LABEL`` for both labels.

The hook never raises and always returns the record the previous factory built.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Any, Callable

from prometheus_client import Counter

METRIC_NAME = 'omi_log_exception_events_total'
MAX_PAIRS = 256
MAX_LABEL_LENGTH = 64
OVERFLOW_LABEL = '_other'
MIN_LEVEL = logging.WARNING

EXCEPTION_EVENTS = Counter(
    'omi_log_exception_events_total',
    'Log records at WARNING or above whose format string names a literal event= and an exception_type=, '
    'by event and exception type (per process, at most 256 pairs, then _other)',
    ['event', 'exception_type'],
)

_MARKER = 'exception_type='
_COUNTED = '_omi_exception_event_counted'
# A literal event name in the format string: not followed by a %-placeholder character.
_EVENT_LITERAL = re.compile(r'(?:^|[\s,;(\[{])event=([a-z][a-z0-9_]{0,63})(?![a-z0-9_%])')
_EXCEPTION_TYPE = re.compile(r'exception_type=([A-Za-z_][A-Za-z0-9_]{0,63})(?![A-Za-z0-9_.])')

_lock = threading.Lock()
_pairs: set[tuple[str, str]] = set()
_installed_factory: Callable[..., logging.LogRecord] | None = None


def parse(msg: Any, formatted: Callable[[], str]) -> tuple[str, str] | None:
    """The (event, exception_type) pair a record carries, or None.

    ``msg`` is the record's format string; ``formatted`` returns the rendered message and is
    called only when the format string already names a literal event and the marker.
    """
    if not isinstance(msg, str) or _MARKER not in msg:
        return None
    event = _EVENT_LITERAL.search(msg)
    if event is None:
        return None
    match = _EXCEPTION_TYPE.search(formatted())
    if match is None:
        return None
    return event.group(1), match.group(1)


def record(event: str, exception_type: str) -> None:
    pair = (event, exception_type)
    if pair not in _pairs:
        with _lock:
            if pair not in _pairs:
                if len(_pairs) >= MAX_PAIRS:
                    pair = (OVERFLOW_LABEL, OVERFLOW_LABEL)
                else:
                    _pairs.add(pair)
    EXCEPTION_EVENTS.labels(event=pair[0], exception_type=pair[1]).inc()


def observe(log_record: logging.LogRecord) -> None:
    """Count one record once, even under a twice-wrapped factory. Never raises."""
    try:
        if log_record.levelno < MIN_LEVEL or getattr(log_record, _COUNTED, False):
            return
        setattr(log_record, _COUNTED, True)
        pair = parse(log_record.msg, log_record.getMessage)
        if pair is not None:
            record(*pair)
    except Exception:
        pass


def install() -> None:
    """Wrap the current log record factory once per process. Idempotent."""
    global _installed_factory
    with _lock:
        current = logging.getLogRecordFactory()
        if current is _installed_factory:
            return

        def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
            log_record = current(*args, **kwargs)
            observe(log_record)
            return log_record

        logging.setLogRecordFactory(factory)
        _installed_factory = factory
