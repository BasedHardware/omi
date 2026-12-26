"""The time an account's owner deleted, and what it means for one piece of sound. Pure rules, no I/O.

``DELETED_TIME_ENABLED`` is ``off`` (default) or ``on``, in exactly these words, as in Go. Any other word stops the
process as it starts: read as off, a misspelled ``on`` would let held sound through. While it is off nothing here is
asked: no document and no field of the deleted time is read, also not one that was left behind.

A recorder's date proves little. After a power loss the necklace goes on from the last time it saved, so new
speech can carry a past date that looks right. That is why the only answer to old sound is ``HOLD``: it is
neither shown nor erased, and it can be let through later. No answer here ever tells a phone that nothing is left
to do, because some released apps then erase their file.

The Go twin is ``backend-go/internal/platform/docstore/deleted_time.go``. Both run
``tests/fixtures/deleted_time_cases.json``.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import math
import os
import time
from typing import Any, Iterable, Mapping, Sequence

# In memory only, on a loaded recording. Stored as ``deleted_spans`` it would start the erasure of its audio.
ACCOUNT_DELETED = '_v3_account_deleted'
COLLECTION = 'deletion_times'
DOCUMENT = 'current'
# A piece that runs into kept time is let through with at most this much deleted time, so that somebody who
# records on while deleting loses nothing.
MAX_STRADDLE_SECONDS = 120.0
# A time set by another machine may be this far ahead of this clock.
CLOCK_SKEW_SECONDS = 300.0
# Sound without a usable date may be older than the deletion for as long as phones still send sound.
UNKNOWN_DATE_DAYS = 60


class Mode(str, Enum):
    OFF = 'off'
    ON = 'on'


_MODES = {'': Mode.OFF, 'off': Mode.OFF, 'on': Mode.ON}


class Verdict(str, Enum):
    KEEP = 'keep'
    HOLD = 'hold'


class DeletedTimeUnreadable(ValueError):
    """The stored time exists but has an unknown shape. Never read it as "nothing was deleted"."""


@dataclass(frozen=True)
class DeletedSpan:
    """``[start, end)`` in epoch seconds. No start means everything before ``end``."""

    start: float | None
    end: float
    set_at: float


class AccountIntervals(list[Any]):
    """The account's intervals, as this pass put them on a recording. A stored field is never of this type."""


def cut_spans(recording: Mapping[str, Any]) -> Any:
    """The stored ``deleted_spans`` as they are. With the switch on, those of the account are added to them."""
    stored = recording.get('deleted_spans')
    if mode() is Mode.OFF:
        return stored
    account = recording.get(ACCOUNT_DELETED)
    return [*(stored or []), *account] if isinstance(account, AccountIntervals) else stored


def mode() -> Mode:
    raw = os.getenv('DELETED_TIME_ENABLED', '')
    if raw not in _MODES:
        raise ValueError('DELETED_TIME_ENABLED must be off or on')
    return _MODES[raw]


def parse_spans(document: dict[str, Any] | None, *, now: float | None = None) -> tuple[DeletedSpan, ...]:
    if document is None:
        return ()
    rows = document.get('spans')
    if document.get('version') != 1 or not isinstance(rows, list):
        raise DeletedTimeUnreadable('version')
    latest = (time.time() if now is None else now) + CLOCK_SKEW_SECONDS
    return tuple(_span(row, latest) for row in rows)


def _span(row: Any, latest: float) -> DeletedSpan:
    # "Everything" is a stored null. A row that lost its start must not grow into it.
    if not isinstance(row, dict) or 'start' not in row:
        raise DeletedTimeUnreadable('span')
    start, end, set_at = (_seconds(row.get(key)) for key in ('start', 'end', 'set_at'))
    if end is None or set_at is None or (start is None and row.get('start') is not None):
        raise DeletedTimeUnreadable('bounds')
    if set_at > latest or end > set_at or (start is not None and start >= end):
        raise DeletedTimeUnreadable('order')
    return DeletedSpan(start, end, set_at)


def _seconds(value: Any) -> float | None:
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return value.timestamp()


def judge(
    spans: Sequence[DeletedSpan], start: float | None, seconds: float | None, *, trusted: bool, now: float
) -> Verdict:
    """What to do with sound recorded over ``[start, start + seconds)`` by its own date."""
    if not spans:
        return Verdict.KEEP
    if (
        not trusted
        or start is None
        or seconds is None
        or not (math.isfinite(start) and math.isfinite(seconds) and start > 0 and seconds > 0)
    ):
        recent = any(now - span.set_at < UNKNOWN_DATE_DAYS * 86400 for span in spans)
        return Verdict.HOLD if recent else Verdict.KEEP
    end = start + seconds
    inside = _covered(spans, start, end)
    if inside <= 0:
        return Verdict.KEEP
    return Verdict.KEEP if seconds - inside > 1e-6 and inside <= MAX_STRADDLE_SECONDS else Verdict.HOLD


def judge_file(spans: Sequence[DeletedSpan], start: float | None, *, trusted: bool, now: float) -> Verdict:
    """The same for a file whose length nobody has measured yet. Kept where the length would decide.

    The send check measures the sound and judges it again.
    """
    if not spans or not trusted or start is None:
        return judge(spans, start, None, trusted=trusted, now=now)
    return Verdict.KEEP if _run(spans, start) <= MAX_STRADDLE_SECONDS else Verdict.HOLD


def _run(spans: Iterable[DeletedSpan], start: float) -> float:
    """How long deleted time goes on without a gap from ``start``."""
    cursor = start
    for span in sorted(spans, key=lambda span: span.start or 0.0):
        if (span.start or 0.0) <= cursor < span.end:
            cursor = span.end
    return cursor - start


def _covered(spans: Iterable[DeletedSpan], start: float, end: float) -> float:
    covered, cursor = 0.0, start
    for low, high in sorted((max(start, span.start or start), min(end, span.end)) for span in spans):
        low = max(low, cursor)
        if high > low:
            covered += high - low
            cursor = high
    return covered


mode()  # refuse a misspelled switch before anything is served
