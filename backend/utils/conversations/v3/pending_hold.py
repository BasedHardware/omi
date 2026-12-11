"""An automatic stretch stays open while a capture beside it still owes its transcript.

A stretch locks ``lock_delay`` after its last landed speech (``outline.stretches``), and a finished card keeps its
boundaries. A batch-lane capture (``BATCH_RECORD_OWNERS``) lands its whole transcript only when it seals and its
batch transcription finishes, so the lock can fire while a capture that overlaps the stretch, or opens within ``GAP``
of its end, still holds the rest of the talk. That speech lands after the locked card and becomes a second card: on
2026-12-07 six automatic cards split 0.2 s to 78 s apart this way, most followed by a late-absorb rewrite. The manual-end cut has this wait (``outline._held_cuts``); this is the automatic one.

``until`` is when such a capture stops holding the lock, by the successor-capture waits
(``policy.successor_hold_until``: ``TRANSCRIPT_WAIT`` from its open while capturing, then ``TRANSCRIPT_WAIT`` from its
close, a Finish bounding it to ``FINISH_WAIT``), or None. It never holds a manual end, a capture that opened after the
stretch would already have locked (a locked card never reopens), or one whose transcript has landed. Kill switch:
``CONVERSATIONS_V3_PENDING_CAPTURE_HOLD``.
"""

from datetime import datetime, timedelta

from config.conversations_v3 import pending_capture_hold_enabled
from utils.conversations.fragment_visibility import BATCH_RECORD_OWNERS
from utils.conversations.v3 import policy

GAP = timedelta(minutes=3)


def _clock(value) -> datetime | None:
    return policy.capture_clock(value)


def until(group, members, now, lock_delay) -> datetime | None:
    """The latest instant a pending capture beside the last stretch ``group`` keeps it from locking, or None."""
    if group.get('manual_end') or not group.get('lines') or not pending_capture_hold_enabled():
        return None
    first, end = group['lines'][0]['start'], group['end']
    due = group['settle_from'] + lock_delay
    # Keep the normal wake until the hold actually prevents a lock. A transcript landing or a Finish
    # can settle the stretch first, leaving an early hold wake to take an idle builder lease.
    if now < due:
        return None
    holds = []
    for row in members:
        if row.get('transcript_segments') or row.get('record_lane_owner') not in BATCH_RECORD_OWNERS:
            continue
        start = _clock(row.get('started_at')) or _clock(row.get('recorded_start'))
        stop = _clock(row.get('finished_at')) or _clock(row.get('recorded_end'))
        if start is None or start >= end + GAP or (stop is not None and stop <= first):
            continue
        if (_clock(row.get('created_at')) or start) >= due:
            continue
        held = policy.successor_hold_until(
            row, now, policy.TRANSCRIPT_WAIT, lambda row=row: not policy.awaiting_batch_transcript(row)
        )
        if held is not None:
            holds.append(held)
    return max(holds, default=None)
