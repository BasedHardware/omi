"""The end of the time in which hidden speech can be brought back (``utils/conversations/v3/deleted_copies.py``).

Then its time is cut out of the recording as the owner's own deletion would have done: no conversation shows it again,
and the purge erases a recording that shows nothing else. Metadata only: no transcript is decoded.

One term for every account: no setting ends it early. Whatever is unknown (a mark, a claim, the list, an answer of Go)
puts the end off for a day, and what is a day late is counted (``metrics.HIDDEN_SPEECH_LATE``).
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import (
    batch_go_privacy,
    batch_pipeline_waiting_sound,
    conversations_v3,
    legal_holds,
    timed_erasure_keeps,
)
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from utils.conversations.lifecycle_clocks import utc
from utils.conversations.v3 import OWNER_DELETED, metrics
from utils.conversations.v3.deleted_copies import (
    HIDDEN_SINCE,
    HIDDEN_SPANS,
    HIDDEN_UNREAD,
    HIDDEN_UNTIL,
    HIDES_SPEECH,
    LATER,
    NOTHING_HIDDEN,
    TERM,
    UNTIL,
    all_named,
    cut_by_owner,
    ended_from_to,
    hidden_by,
    term_cut_already,
    term_cuts,
)

PAGE = 500
# Go looks for words whose time is over every ten minutes, and erases them an hour late.
AFTER_GO = timedelta(hours=1)
# The end waits for words that Go hid later, but not longer than this: 30 days are the most for all of it.
FOR_GO = timedelta(days=3)


# Nothing of what was over is left, or its erasure begins now.
ENDED = frozenset({'cut', 'erased', 'shown', 'changed'})


def due(client: Any, now: datetime) -> list[tuple[str, str]]:
    """The oldest recordings whose time is over, as owner and id."""
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter(HIDDEN_UNTIL, '<=', now))
        .order_by(HIDDEN_UNTIL)
        .limit(PAGE)
        .select([])
    )
    paths = [doc.reference.path.split('/') for doc in query.stream()]
    return [(path[1], path[3]) for path in paths if len(path) == 4 and path[0] == 'users']


def end(client: Any, uid: str, rid: str, now: datetime) -> str:
    """Cut the hidden time out of one recording. Returns what was done, for the counter."""
    try:
        return _end(client, uid, rid, now)
    except Exception:
        try:
            # Not first in the queue again: it would hold up the others and fail every sweep.
            row = _put_off(client, uid, rid, now)
        except Exception:
            row = None  # It stays the first, so somebody has to hear of it.
        try:
            _note_late(_read(client, uid, rid) if row is None else row, now, 'failed')
        except Exception:
            # Nobody can say how late it is. The first failure is the one to report.
            metrics.safe_metric(lambda: metrics.HIDDEN_SPEECH_LATE.labels('failed').inc())
        raise


def _read(client: Any, uid: str, rid: str) -> dict[str, Any]:
    return client.collection('users').document(uid).collection('conversations').document(rid).get().to_dict() or {}


def _over(row: dict[str, Any], now: datetime) -> bool:
    until = utc(row.get(HIDDEN_UNTIL))
    return until is not None and until <= now


def _pass(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {'v3_pending': True, 'v3_pending_since': row.get('v3_pending_since') or now}


def _a_day_later(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    """When to look again. What keeps the hidden speech does not keep new speech that nobody could tell from it: the
    builder shows that as soon as it can read again what is hidden."""
    unread = row.get(HIDDEN_UNREAD) and all_named(row) and not row.get(OWNER_DELETED) and not row.get('deleted')
    return {HIDDEN_UNTIL: now + LATER, **(_pass(row, now) if unread else {})}


def _put_off(client: Any, uid: str, rid: str, now: datetime) -> dict[str, Any]:
    """Look again a day later. Returns the recording as it was."""
    ref = client.collection('users').document(uid).collection('conversations').document(rid)

    @firestore.transactional
    def later(tx: Any) -> dict[str, Any]:
        row = ref.get(transaction=tx).to_dict() or {}
        if _over(row, now):
            tx.update(ref, _a_day_later(row, now))
        return row

    return later(client.transaction())


def _note_late(row: dict[str, Any], now: datetime, outcome: str) -> None:
    """Count hidden speech that is still there a day after its end, by what stops it, and a look that came a day late.
    It is still there in a recording that shows nothing else, also after the cut, until that recording is erased. An end
    that nobody knows counts too. An alert reads this: three days are left then (``deleted_copies.TERM``)."""
    hidden = row.get(HIDDEN_SPANS) or []
    ends = [utc(span.get(UNTIL)) for span in hidden] or ([None] if row.get(HIDES_SPEECH) else [])
    if row.get(HIDDEN_UNREAD) and not ends:  # New speech that waits for a pass, and nothing else is hidden any more.
        since = utc(row.get(HIDDEN_SINCE))
        ends = [since and since + TERM]
    if _shows_nothing(row, []):
        # A part that was hidden later keeps the first one stored: that counts from when it was hidden.
        since = utc(row.get(HIDDEN_SINCE))
        ends += [since and since + TERM] if hidden else [utc(cut.get(UNTIL)) for cut in term_cut_already(row)]
    look = utc(row.get(HIDDEN_UNTIL))
    if outcome not in ENDED and any(end is None or now - end > LATER for end in ends):
        metrics.safe_metric(lambda: metrics.HIDDEN_SPEECH_LATE.labels(outcome).inc())
    elif look is not None and now - look > LATER:
        metrics.safe_metric(lambda: metrics.HIDDEN_SPEECH_LATE.labels('not_looked_at').inc())


def not_reached(client: Any, uid: str, rid: str, now: datetime) -> None:
    """The sweep had no time for this recording, the first in the queue."""
    _note_late(_read(client, uid, rid), now, 'changed')


def _why_kept(client: Any, uid: str, now: datetime, tx: Any = None) -> str | None:
    """Why this account's speech stays although its time is over. Read in the transaction of the cut, so that a hold or
    a deletion of the account that begins meanwhile stops it. The list of accounts stops timers, not their owners."""
    hold = client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=tx)
    if (legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'):
        return 'legal_hold'
    marker = account_deletion_document(uid, firestore_client=client).get(transaction=tx)
    if account_deletion_marker_blocks_access(
        marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
    ):
        return 'owner_deleting'  # It goes with the account, or stays when its owner keeps the account.
    return timed_erasure_keeps.why_kept(uid, now, firestore_client=client, transaction=tx)


def _asked_for(client: Any, uid: str, tx: Any, row: dict[str, Any]) -> bool | None:
    """Whether an operator opened one of the deletions behind the hidden speech. None when nobody can know."""
    marks = client.collection('users').document(uid).collection('deleted_conversations')
    found = [marks.document(mark).get(transaction=tx) for mark in hidden_by(row)]
    if any((mark.to_dict() or {}).get('late_sound_shown_at') for mark in found):
        return True
    return False if all_named(row) and all(mark.exists for mark in found) else None


def _shows_nothing(row: dict[str, Any], cuts: list[Any]) -> bool:
    """Whether no conversation shows anything of a recording that the term cut. A move to v3 can still be undone."""
    return (
        bool(cuts or term_cut_already(row))
        and bool(row.get('recording'))
        and not row.get('claims')
        and not row.get('v3_backfill_run')
    )


def _erases(row: dict[str, Any], cuts: list[Any], left: list[Any]) -> bool:
    """Whether the end of the term erases the whole recording. One that is not finished, or has another hidden part that
    waits for its own term, is looked at again."""
    return _shows_nothing(row, cuts) and not left and row.get('status') == 'completed'


def _erasure_goes_on(row: dict[str, Any]) -> bool:
    """Its erasure has begun, so nothing can be shown again, and something of it is still stored."""
    return bool(row.get('deleted') and row.get('v3_audio_purge_pending'))


def _waits(client: Any, uid: str, rid: str, row: dict[str, Any], erases: bool) -> tuple[datetime | None, bool]:
    """Until when Go keeps other words of this time, and whether sound of the recording is still to be shown.

    The cut keeps words that Go hid later from being brought back, and so does the erasure, which takes the recordings
    that were merged into this one too. The erasure also takes sound that nobody was shown yet, for example while it
    waits for the plan's allowance, and nobody deleted that.
    """
    recordings = sorted({rid, *conversations_v3.go_purge_sources(uid, rid, owed=False, firestore_client=client)})
    first, last = ended_from_to(row)
    times = [at.timestamp() for at in (utc(row.get('started_at')), utc(row.get('finished_at'))) if at is not None]
    start, finish = min(first, *times), max(last, *times)
    # Asked first: a release hands this sound over to Go or Batch, and it must not pass between two questions. No
    # release takes sound for a recording of a server lane (``go_backfill.supports_target``), with or without a term.
    held = (
        erases
        and not row.get('record_lane_owner')
        and batch_pipeline_waiting_sound.held(client, uid, rid, start, finish)
    )
    go = batch_go_privacy.still_in_go(uid, recordings, first, last)
    sound = erases and (
        held or go.sound_waits or batch_pipeline_waiting_sound.waits(client, uid, recordings, start, finish)
    )
    return go.until, sound


def _end(client: Any, uid: str, rid: str, now: datetime) -> str:
    ref = client.collection('users').document(uid).collection('conversations').document(rid)
    before = ref.get().to_dict() or {}
    go_until, sound_waits, erases = None, False, False
    if not before.get('deleted') and _over(before, now) and (before.get(HIDDEN_SPANS) or term_cut_already(before)):
        if kept := _why_kept(client, uid, now):
            # Asked before Go and Batch, which nobody needs then.
            _note_late(_put_off(client, uid, rid, now), now, kept)
            return kept
        erases = _erases(before, *term_cuts(before, now))
        go_until, sound_waits = _waits(client, uid, rid, before, erases)

    @firestore.transactional
    def cut(tx: Any) -> str:
        row = ref.get(transaction=tx).to_dict() or {}
        if not _over(row, now):
            return 'changed'
        if row.get('deleted') and not _erasure_goes_on(row):
            # Erased, or merged: its words are in the other recording, which has a time of its own.
            tx.update(ref, NOTHING_HIDDEN)
            return 'changed'
        kept = _why_kept(client, uid, now, tx)
        if row.get('deleted'):
            tx.update(ref, {HIDDEN_UNTIL: now + LATER})
            return kept or 'not_erased'
        asked_for = _asked_for(client, uid, tx, row)
        if kept or asked_for is None:
            tx.update(ref, _a_day_later(row, now))
            return kept or 'mark_gone'
        if (row.get('v3_pending') or row.get(HIDDEN_UNREAD) or asked_for) and not row.get(OWNER_DELETED):
            # The builder decides: the hidden speech may be shown again, and new speech of this recording not be shown yet.
            # The sweep wakes it when nobody else does. Not for a recording that its owner deleted: the builder makes no
            # conversation of it any more.
            tx.update(ref, {**_pass(row, now), HIDDEN_UNTIL: now + LATER})
            return 'pass_owed'
        cuts, left = term_cuts(row, now)
        ends = [end for span in row.get(HIDDEN_SPANS) or [] if (end := utc(span[UNTIL])) is not None]
        if cuts and go_until is not None and ends and go_until + AFTER_GO <= min(ends) + FOR_GO:
            tx.update(ref, {HIDDEN_UNTIL: max(go_until, now) + AFTER_GO})
            return 'go_waits'
        shows_nothing, erase = _shows_nothing(row, cuts), _erases(row, cuts, left) and not sound_waits
        if erase and not erases:
            # It showed something a moment ago, so nobody asked what of it still waits.
            tx.update(ref, {HIDDEN_UNTIL: now + LATER})
            return 'changed'
        looks = [end for span in left if (end := utc(span[UNTIL])) is not None]
        waiting: dict[str, Any] = {HIDDEN_SPANS: left} if left else {HIDES_SPEECH: False, **NOTHING_HIDDEN}
        if shows_nothing:
            # Also when the purge erases it now: whatever stops the purge is found a day later. The first hidden part is
            # stored until then, also when another one is hidden meanwhile.
            looks.append(now + LATER)
            waiting[HIDDEN_SINCE] = row.get(HIDDEN_SINCE)
        tx.update(
            ref,
            {
                'deleted_spans': [*(row.get('deleted_spans') or []), *cuts],
                **waiting,
                HIDDEN_UNTIL: min(looks, default=None),
                **({'v3_audio_purge_pending': True} if erase else {}),
            },
        )
        if erase:
            return 'not_erased' if row.get('v3_audio_purge_pending') else 'erased'
        if cuts:
            return 'cut'
        if shows_nothing:
            return 'sound_waits' if sound_waits else 'part_waits' if left else 'not_finished'
        return 'changed' if left else 'shown'

    outcome = cut(client.transaction())
    _note_late(before, now, outcome)
    return outcome


def _by_the_term(row: dict[str, Any]) -> bool:
    """Whether this erasure is the end of a term, and not one that the owner's own deletion began."""
    return bool(row.get('v3_audio_purge_pending') and term_cut_already(row) and not cut_by_owner(row))


def kept_by_now(client: Any, uid: str, row: dict[str, Any], tx: Any) -> bool:
    """Asked in the transaction that begins the erasure: a hold, a list or a deletion of the account can have come since
    ``erasure_waits``. The next sweep then puts it off."""
    return _by_the_term(row) and _why_kept(client, uid, datetime.now(timezone.utc), tx) is not None


def erasure_waits(uid: str, rid: str, *, firestore_client: Any = None) -> bool:
    """Asked right before a recording is erased. Time has passed since its term ended: what stops the erasure of the
    recording then stops it now, for a day. Not an erasure that the owner's own deletion began."""
    client = firestore_client or conversations_v3.get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(rid)
    now = datetime.now(timezone.utc)

    row = ref.get().to_dict() or {}
    if not _by_the_term(row):
        return False
    if not _why_kept(client, uid, now) and not _waits(client, uid, rid, row, True)[1]:
        return False

    @firestore.transactional
    def later(tx: Any) -> bool:
        row = ref.get(transaction=tx).to_dict() or {}
        if not _by_the_term(row):
            return False
        if _erasure_goes_on(row):
            # Nobody can take it back any more: it stays owed, or what is left would stay for good.
            tx.update(ref, {'v3_audio_purge_retry_after': now + LATER})
            return True
        # Not only a later look: sound that is sent to a recording with this bit is refused as deleted.
        tx.update(ref, {'v3_audio_purge_pending': False, HIDES_SPEECH: False, HIDDEN_UNTIL: now + LATER})
        return True

    return later(client.transaction())
