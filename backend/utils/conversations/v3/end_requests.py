"""When each End request reached the server, kept for every account (measurement only).

The End instant used to be stored only for accounts with experiment ``end_open_conversation``
(``v3_manual_cut_at``), and only an app with its own flag on sends the tap time. So the time from End to
a title or a summary could not be measured the same way for accounts with and without the experiment.
The arrival of the End request at the server exists for every account and every app build. ``note``
stores it as one small document (``database/conversations_v3_end_requests.py``), so it outlives the wait
for the summary; ``match`` finds the request that ended a conversation; ``at_summary`` feeds the series of
``metrics.observe_end_request`` and hands the instant to the summary pass's own settle write, which stamps
it on the row (``v3_end_requested_at``).

The request leaves the phone some time after the person pressed End (the app waits for its last audio, by
rules that differ between experiments), so the arrival alone cannot show that wait. The app therefore sends
the tap instant with every End request, whatever its experiments (``TAPPED_AT_HEADER``). ``tap`` accepts it
only when it is plausible against the arrival, ``note`` stores it in the same document, ``match`` returns
both and the same settle write stamps it (``v3_end_tapped_at``). An app build from before the header sends none
and is measured from the arrival only.

No experiment is read here and nothing in the product reads what is stored: a missing note, a missing
match, a missing or unusable tap or a database fault changes no End, no builder pass and no other write.
``note`` is one write and ``match`` one one-row read, each with a short deadline and no retry, and neither
raises.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from database import conversations_v3_end_requests as requests_db
from utils.conversations.v3 import metrics, policy
from utils.summary_quality import valid_title

logger = logging.getLogger(__name__)

# The window a conversation's End request must arrive in, around its last speech (``finished_at``).
# Speech is stamped by the phone's clock and the request by the server's, so a request may read as slightly
# earlier than the last speech. With the default timing a conversation closes by itself five minutes after
# its last speech, so an End that comes before its first summary is not later than that plus a builder
# pass and a slow or retried request.
EARLY = timedelta(seconds=60)
LATE = timedelta(minutes=10)

# The instant the person pressed End, as seconds since the epoch on the phone's clock. Sent with every End
# request by an app build that knows the header, with every experiment off or on; read for every account.
TAPPED_AT_HEADER = 'X-Omi-End-Tapped-At'
# A tap is kept only when it is plausible against the arrival of its own request. Ahead: the request cannot
# arrive before the tap, so anything later than the arrival is clock skew; the same 5 s the End time of
# ``manual_cuts`` allows. Behind: between the tap and the request the app waits for the pendant's closing
# packet (1.5 s at most), for its file queue (2 s at most with ``end_open_conversation``, until the queue is
# drained without it) and for one retry of the request. Ten minutes covers a slow drain and matches the
# oldest End time ``manual_cuts`` accepts and the top bucket of the tap-to-request series; an older tap is
# a phone clock that is behind, or a drain so long that the request is counted ``stale`` and not timed.
TAP_MAX_AHEAD = timedelta(seconds=5)
TAP_MAX_BEHIND = timedelta(minutes=10)


class EndRequest(NamedTuple):
    """One stored End request: when it arrived, and the tap instant it carried (None when it carried none)."""

    at: datetime
    tapped_at: datetime | None = None


def read_tap(value, arrived_at: datetime) -> tuple[datetime | None, str]:
    """The tap header as an instant and what it was: ``accepted``, ``absent``, ``malformed``, ``ahead``
    (later than the arrival by more than ``TAP_MAX_AHEAD``) or ``stale`` (older than ``TAP_MAX_BEHIND``).
    Only an accepted tap is returned. Pure."""
    if not isinstance(value, str):
        return None, 'absent'
    try:
        tapped = datetime.fromtimestamp(float(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None, 'malformed'
    if tapped > arrived_at + TAP_MAX_AHEAD:
        return None, 'ahead'
    if tapped < arrived_at - TAP_MAX_BEHIND:
        return None, 'stale'
    return tapped, 'accepted'


def tap(uid: str, value, arrived_at: datetime | None = None) -> datetime | None:
    """The tap instant an End request carried, when plausible; counts the request and observes the wait
    from the tap to the arrival. Every account, whatever its experiments; never raises."""
    try:
        arrived = policy.capture_clock(arrived_at) or datetime.now(timezone.utc)
        tapped, result = read_tap(value, arrived)
        metrics.safe_metric(lambda: metrics.observe_end_tap(uid, result, arrived, tapped))
        return tapped
    except Exception as error:
        logger.warning('event=v3_end_request outcome=tap_error exception_type=%s', type(error).__name__)
        return None


def note(uid: str, at: datetime | None = None, tapped_at: datetime | None = None) -> None:
    """Store the arrival instant of one End request, and the tap instant it carried (``tap``) with it.
    Every account, whatever its experiments; one bounded write; never raises."""
    try:
        arrived = policy.capture_clock(at) or datetime.now(timezone.utc)
        requests_db.record(uid, arrived, policy.capture_clock(tapped_at) if isinstance(tapped_at, datetime) else None)
    except Exception as error:
        logger.warning('event=v3_end_request outcome=note_error exception_type=%s', type(error).__name__)


def match(uid: str, finished_at, now: datetime | None = None, *, started_at=None) -> EndRequest | None:
    """The End request that ended a conversation whose last speech is ``finished_at``, or None.

    The earliest stored request that arrived no earlier than ``EARLY`` before the last speech, no earlier than
    the conversation's first speech (``started_at``, when given) and no later than ``LATE`` after the last
    speech. Earliest, because a repeated or retried End follows the one the person pressed. The first-speech
    bound keeps the End of the conversation before this one out when this one is shorter than ``EARLY``.
    One bounded one-row read. None when nothing was stored in the window, the times are unusable, or on
    any fault; never raises.
    """
    try:
        finished = policy.capture_clock(finished_at) if isinstance(finished_at, datetime) else None
        if finished is None:
            return None
        low = finished - EARLY
        started = policy.capture_clock(started_at) if isinstance(started_at, datetime) else None
        if started is not None:
            low = max(low, started)
        high = min(finished + LATE, policy.capture_clock(now) or datetime.now(timezone.utc))
        if high < low:
            return None
        found = requests_db.first_between(uid, low, high)
        if found is None:
            return None
        at, tapped = policy.capture_clock(found[0]), policy.capture_clock(found[1])
        return EndRequest(at, tapped) if at is not None and low <= at <= high else None
    except Exception as error:
        logger.warning('event=v3_end_request outcome=match_error exception_type=%s', type(error).__name__)
        return None


def at_summary(uid: str, row, stored_at: datetime | None, result=None) -> dict[str, Any]:
    """For a summary pass about to settle ``row``: observe the End series and return the settle's extra arguments.

    ``row`` is the conversation as the pass loaded it, ``stored_at`` when the pass stored its summary (None
    when it wrote none) and ``result`` the conversation it stored. Only a user-ended derived row that is
    not backfilled and not a rewrite is looked at, the same rows for every account. The series are observed
    once, by the pass that stored the row's first summary. The returned ``end_requested_at`` (absent when
    the row already carries the stamp or no request was found) rides ``settle_processing``'s own write, and
    with it ``end_tapped_at`` when that request carried a tap. Never raises.
    """
    try:
        if not (row.get('v3_derived') and row.get('manual_end') and metrics.summary_latency_eligible(row)):
            return {}
        known = row.get(metrics.END_REQUESTED_FIELD)
        known = policy.capture_clock(known) if isinstance(known, datetime) else None
        if known is not None:
            tapped = row.get(metrics.END_TAPPED_FIELD)
            found = EndRequest(known, policy.capture_clock(tapped) if isinstance(tapped, datetime) else None)
        else:
            found = match(uid, row.get('finished_at'), started_at=row.get('started_at'))
        requested, tapped = found if found is not None else (None, None)
        if stored_at is not None and metrics.first_summary_store(row):
            title_at = row.get(metrics.FIRST_TITLE_FIELD)
            if not isinstance(title_at, datetime):
                # No stamp: either this summary gave the row its first valid title, or the title is older
                # than the stamp and its time is not known.
                had_title = valid_title((row.get('structured') or {}).get('title'))
                new_title = valid_title(getattr(getattr(result, 'structured', None), 'title', None))
                title_at = stored_at if new_title and not had_title else None
            metrics.safe_metric(lambda: metrics.observe_end_request(uid, requested, stored_at, title_at, tapped))
            logger.info('event=v3_end_request outcome=%s', 'matched' if requested is not None else 'missing')
        if requested is None or known is not None:
            return {}
        return {'end_requested_at': requested, **({'end_tapped_at': tapped} if tapped is not None else {})}
    except Exception as error:
        logger.warning('event=v3_end_request outcome=summary_error exception_type=%s', type(error).__name__)
        return {}
