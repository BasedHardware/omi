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
from datetime import datetime, timedelta, timezone
from enum import Enum
import math
import os
import time
from typing import Any, Iterable, Iterator, Mapping, Sequence

# In memory only, on a loaded recording. Stored as ``deleted_spans`` it would start the erasure of its audio.
ACCOUNT_DELETED = '_v3_account_deleted'
COLLECTION = 'deletion_times'
DOCUMENT = 'current'
# A time set by another machine may be this far ahead of this clock.
CLOCK_SKEW_SECONDS = 300.0
# How long a file of the phone is. The upload door knows only when one starts.
FILE_SECONDS = 60.0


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


def parse_lifted(document: dict[str, Any] | None) -> tuple[DeletedSpan, ...]:
    """Times that were taken back. They only let waiting files pass the age limit, so a damaged row lets none pass."""
    lifted = []
    for row in (document or {}).get('lifted') or ():
        try:
            lifted.append(_span(row, math.inf))
        except DeletedTimeUnreadable:
            continue
    return tuple(lifted)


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


def judge(spans: Sequence[DeletedSpan], start: float | None, seconds: float | None, *, trusted: bool) -> Verdict:
    """What to do with sound recorded over ``[start, start + seconds)`` by its own date.

    Sound without a sure date waits for as long as the time stands: nothing here can say that it is new.
    """
    if not spans:
        return Verdict.KEEP
    if (
        not trusted
        or start is None
        or seconds is None
        or not (math.isfinite(start) and math.isfinite(seconds) and start > 0 and seconds > 0)
    ):
        return Verdict.HOLD
    end = start + seconds
    return Verdict.HOLD if any((span.start or 0.0) < end and start < span.end for span in spans) else Verdict.KEEP


def judge_file(spans: Sequence[DeletedSpan], start: float | None, *, trusted: bool) -> Verdict:
    """The same for a file whose length nobody has measured yet.

    One that starts up to ``FILE_SECONDS`` before a deleted period may run into it, so it stays on the phone too. The
    send check measures a longer one and holds it then.
    """
    if not spans or not trusted or start is None:
        return judge(spans, start, None, trusted=trusted)
    return Verdict.HOLD if may_touch(spans, start) else Verdict.KEEP


def judge_unit(spans: Sequence[DeletedSpan], job: Mapping[str, Any]) -> Verdict:
    """The same for a stored batch unit, by the clock its job row carries."""
    start, seconds = (_number(job.get(key)) for key in ('capture_at', 'duration_seconds'))
    trusted = job.get('capture_time_trust') != 'untrusted' and not job.get('capture_clock_reset')
    return judge(spans, start, seconds, trusted=trusted)


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def may_touch(spans: Iterable[DeletedSpan], start: float) -> bool:
    """Whether a file that starts here can hold sound of one of these times."""
    return any((span.start or 0.0) - FILE_SECONDS < start < span.end for span in spans)


def reaching(recording: Mapping[str, Any], intervals: list[dict[str, datetime]]) -> list[dict[str, datetime]]:
    """The account's deleted intervals that touch this recording: its lines count, not only the end it states.

    Without a clock it cannot be told, so all do.
    """
    if not intervals:
        return []
    try:
        origin = _clock(recording.get('started_at') or recording.get('recorded_start'))
        offsets = [0.0, *_line_offsets(recording.get('transcript_segments'))]
        first, last = (origin + timedelta(seconds=at) for at in (min(offsets), max(offsets)))
        last = max(last, _clock(recording.get('finished_at')))
    except (TypeError, ValueError, OverflowError):
        return intervals
    return [span for span in intervals if first < span['end'] and last > span['start']]


def _clock(value: Any) -> datetime:
    at = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _line_offsets(lines: object) -> Iterator[float]:
    for line in lines if isinstance(lines, list) else ():
        for key in ('start', 'end') if isinstance(line, Mapping) else ():
            if line.get(key) is not None:
                offset = _number(line[key])
                if offset is None or not math.isfinite(offset):
                    raise ValueError('offset')
                yield offset


mode()  # refuse a misspelled switch before anything is served
