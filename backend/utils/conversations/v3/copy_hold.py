"""An upload copy of a live batch capture stays out of grouping until that capture's transcript lands (#27916).

While a phone captures on the batch lane (``record_lane_owner=batch_live_v1``) the socket delivers the audio, and the
capture's transcript lands only after it seals. The phone meanwhile uploads its own copy of the same audio. Sync intake
binds that upload recording to the live capture (``sync_bridge_pending.target_id``) but keeps it as a recording of its
own, and it has a transcript long before the live capture does. So the builder grouped the copy first: it became
conversations of its own, cut wherever its pieces landed more than the silence gap apart, and when the live transcript
landed its speech before the copy's first minute became one more conversation overlapping them.

A copy nothing has placed yet (no claims), bound to a live batch capture from the same device, is left out of grouping
(``outline.COPY_HOLD``) until that capture's transcript lands. Both then group together, and the duplicate rules show
the speech once. The wait is the successor-capture wait (``policy.successor_hold_until``) with ``LIVE_WAIT`` as its
capturing window: absolute deadlines on server stamps, ``TRANSCRIPT_WAIT`` after the capture closes, ``FINISH_WAIT``
after a Finish, none after a failure receipt. Past it the copy groups as before, so a lost live transcript never hides
the copy's speech for good. Kill switch: ``CONVERSATIONS_V3_UPLOAD_COPY_HOLD``.
"""

from collections.abc import Mapping
from datetime import timedelta

from utils.conversations.fragment_visibility import BATCH_RECORD_OWNERS
from utils.conversations.v3 import policy, receipt_copy
from utils.sync.bridge_pending import FIELD as BRIDGE_FIELD

LIVE_OWNER = 'batch_live_v1'
# How long a capturing live target holds its copy, from the capture's open. Listen does not rotate batch-lane captures
# in production (CONVERSATIONS_V3_RECORDING_ROTATION off), so one capture can run a whole meeting (52 minutes in the
# reported one). Past two hours of capturing the copy groups as before.
LIVE_WAIT = timedelta(hours=2)
# The copy's device clock may sit up to this far from the server capture clock (receipt matching allows the same).
CLOCK_SLACK = timedelta(seconds=receipt_copy.MAX_OFFSET)
# While the capture is open, how often a held copy is looked at again: its close starts the shorter wait after it.
# A close normally wakes the builder itself (service.recording_short_path); this bounds the delay when none does.
RECHECK = timedelta(minutes=5)


def target_id(row):
    """The live capture an unplaced upload copy is bound to, or None."""
    state = row.get(BRIDGE_FIELD)
    target = state.get('target_id') if isinstance(state, Mapping) else None
    device = row.get('client_device_id')
    if (
        not isinstance(target, str)
        or not target
        or target == row.get('id')
        or row.get('record_lane_owner') in BATCH_RECORD_OWNERS
        or row.get('sync_live_target') is True
        or row.get('claims')
        or not isinstance(device, str)
        or not device
    ):
        return None
    return target


def until(copy, target, now):
    """Until when the live capture ``target`` holds its upload ``copy`` out of grouping, or None.

    ``target`` is the live capture's row or its capture fields. Its transcript has landed once it no longer awaits its
    batch transcript (``policy.awaiting_batch_transcript``: the projection receipt or speech, as ``pending_hold`` asks).
    """
    opened = policy.capture_clock(policy.field(target, 'started_at'))
    start = policy.capture_clock(copy.get('started_at'))
    if (
        policy.field(target, 'record_lane_owner') != LIVE_OWNER
        or not policy.flag(target, 'recording')
        or policy.field(target, 'client_device_id') != copy.get('client_device_id')
        or any(policy.field(target, key) for key in ('deleted', 'discarded', 'sync_merged_into'))
        or policy.field(target, 'data_protection_level') == 'private'
        or opened is None
        or start is None
        # A copy of audio the socket delivered starts inside the capture.
        or start < opened - CLOCK_SLACK
    ):
        return None
    return policy.successor_hold_until(target, now, LIVE_WAIT, lambda: not policy.awaiting_batch_transcript(target))


def look_again(target, until, now):
    """When the next pass decides again about a copy ``target`` holds until ``until``: that deadline, or sooner, while the
    capture is still open, the next RECHECK step counted from its open. Every pass names the same steps, so the wakes
    of several passes are one task."""
    opened = policy.capture_clock(policy.field(target, 'created_at')) or policy.capture_clock(
        policy.field(target, 'started_at')
    )
    status = policy.field(target, 'status')
    capturing = status == 'in_progress' or (status == 'processing' and policy.capture_first_closed_at(target) is None)
    if opened is None or now < opened or not capturing:
        return until
    return min(until, opened + ((now - opened) // RECHECK + 1) * RECHECK)
