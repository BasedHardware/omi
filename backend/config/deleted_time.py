"""The time an account's owner deleted, and what it means for one piece of sound. Pure rules, no I/O.

Sound recorded before such a border must not come back when a device sends it later. It is stopped on its way in and
before it is transcribed, kept as it is, and listed for a person. No reader of conversations knows about it.

``DELETED_TIME_ENABLED`` is ``off`` (default) or ``on``, in exactly these words, as in Go. Any other word stops the
process as it starts: read as off, a misspelled ``on`` would let held sound through.

A recorder's date proves little: after a power loss a necklace goes on from the last time it saved, so new speech can
carry an old date, and a clock that runs ahead gives old speech a new one. So the rule is: **a time that is not proven is
neither published nor erased. The phone keeps the sound, and a person can let it through** (``passes``). A time is proven
if nothing cast doubt on the recorder's clock and it is at least ``MARGIN_SECONDS`` away from every border.

The Go twin is ``backend-go/internal/platform/docstore/deleted_time.go``. Both run
``tests/fixtures/deleted_time_cases.json``.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import hashlib
import math
import os
from typing import Any, Mapping

COLLECTION = 'deletion_times'
DOCUMENT = 'current'
# An upload dated up to a day ahead passes as well-dated (``is_implausible_future_capture_time``), so a clock can be this
# far off without anybody noticing. Sound this near to a border waits, on both sides. A border must be as old when it is
# set, so that what is recorded from then on never waits because of this.
MARGIN_SECONDS = 86400.0
# An upload that was stored until this long after a time was set may have passed a door that did not know the time yet.
# Nothing stored says whether its app marks the clocks it guessed, so its date is not proven.
SETTLED_SECONDS = 3600.0
# How long a stored piece waits before it is asked again. Longer than the merge waits for a unit in front, so the owner's
# later sound passes one that waits here.
HOLD_SECONDS = 3600
# Far ahead as seconds, and 1973 as milliseconds: from here on a number is no recording time.
NO_TIME = 1e11


class Mode(str, Enum):
    OFF = 'off'
    ON = 'on'


_MODES = {'': Mode.OFF, 'off': Mode.OFF, 'on': Mode.ON}


class Verdict(str, Enum):
    KEEP = 'keep'
    HOLD = 'hold'


class DeletedTimeUnreadable(ValueError):
    """What the account deleted could not be read. Never take it for "nothing was deleted"."""


@dataclass(frozen=True)
class Span:
    """``[start, end)`` in epoch seconds. No start means everything before ``end``."""

    start: float | None
    end: float

    def touches(self, start: float, end: float) -> bool:
        return (self.start is None or _micros(self.start) < _micros(end)) and _micros(start) < _micros(self.end)

    def contains(self, start: float, end: float) -> bool:
        return (self.start is None or _micros(self.start) <= _micros(start)) and _micros(end) <= _micros(self.end)


@dataclass(frozen=True)
class Account:
    """What the owner deleted, what of it a person let through since, and which of these times were taken back.

    A pass opens a border that still stands. A time taken back does not: another one can cover the same sound.
    ``items`` are single things without a time of their own that a person let through (``item_id``). ``since`` is when the
    latest of the ``spans`` was set.
    """

    spans: tuple[Span, ...] = ()
    passes: tuple[Span, ...] = ()
    lifted: tuple[Span, ...] = ()
    items: frozenset[str] = frozenset()
    since: float = 0.0

    @property
    def listed(self) -> bool:
        return bool(self.spans or self.passes or self.lifted)


NOTHING = Account()


def mode() -> Mode:
    raw = os.getenv('DELETED_TIME_ENABLED', '')
    if raw not in _MODES:
        raise ValueError('DELETED_TIME_ENABLED must be off or on')
    return _MODES[raw]


def parse(document: Mapping[str, Any] | None) -> Account:
    """Refuse a document of another shape. "Everything" is a stored null: a row that lost its start must not grow into it."""
    if document is None:
        return NOTHING
    version, rows = document.get('version'), [
        document.get('spans'),
        document.get('passes', []),
        document.get('lifted', []),
    ]
    # Firestore keeps true, 1 and 1.0 apart, and so does Go.
    if type(version) is not int or version != 1 or not all(isinstance(one, list) for one in rows):
        raise DeletedTimeUnreadable('version')
    spans, passes, lifted = (tuple(_span(row) for row in one or ()) for one in rows)
    set_at = [_seconds(row.get('set_at')) for row in rows[0] or ()]
    since = math.inf if None in set_at else max((at for at in set_at if at is not None), default=0.0)
    return Account(spans, passes, lifted, _items(document.get('items', [])), since)


def _items(rows: Any) -> frozenset[str]:
    if not isinstance(rows, list) or not all(
        isinstance(row, Mapping) and isinstance(row.get('item'), str) for row in rows
    ):
        raise DeletedTimeUnreadable('items')
    return frozenset(row['item'] for row in rows)


def item_id(key: str) -> str:
    """The name of one waiting thing in the list for a person. Go builds the same one for a stored piece."""
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def _span(row: Any) -> Span:
    if not isinstance(row, Mapping) or 'start' not in row:
        raise DeletedTimeUnreadable('span')
    start, end = _seconds(row['start']), _seconds(row.get('end'))
    if end is None or (start is None and row['start'] is not None) or (start is not None and start >= end):
        raise DeletedTimeUnreadable('bounds')
    return Span(start, end)


def _seconds(value: Any) -> float | None:
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return value.timestamp()


def judge(
    account: Account, start: float | None, seconds: float | None, *, trusted: bool, item: str | None = None
) -> Verdict:
    """What to do with sound recorded over ``[start, start + seconds)`` by its own date.

    Sound without a sure date waits as long as the account has a border: nothing here can say that it is new.
    """
    if not account.spans or item in account.items:
        return Verdict.KEEP
    start, seconds = sound(start), sound(seconds)
    if start is None or seconds is None:
        return Verdict.HOLD
    end = start + seconds
    if any(span.contains(start, end) for span in account.passes):
        return Verdict.KEEP
    if not trusted:
        return Verdict.HOLD
    near = any(span.touches(start - MARGIN_SECONDS, end + MARGIN_SECONDS) for span in account.spans)
    return Verdict.HOLD if near else Verdict.KEEP


def let_through(account: Account, start: float | None, seconds: float, item: str | None = None) -> bool:
    """Whether a piece that may go on (``judge``) waited for a person before. It may then be of any age."""
    opened = (*account.passes, *account.lifted)
    dated = start is not None and any(span.contains(start, start + seconds) for span in opened)
    return dated or item in account.items


def _micros(value: float) -> int:
    """Whole microseconds, as Firestore stores them and as Go compares them (``captureInstant``)."""
    part, whole = math.modf(value)
    return int(whole) * 1_000_000 + math.floor(part * 1e6 + 0.5)


def sound(value: Any) -> float | None:
    """The start or the length of a recording, or None for a number that can be neither."""
    return value if isinstance(value, (int, float)) and 0 < value < NO_TIME else None


def readable(row: Mapping[str, Any]) -> dict[str, Any]:
    """A listed row whose numbers a person can read and decide by."""
    return {**row, 'start': sound(row.get('start')), 'seconds': sound(row.get('seconds'))}


mode()  # refuse a misspelled switch before anything is served
