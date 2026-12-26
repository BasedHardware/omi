"""The end of the time in which hidden speech can be brought back (``utils/conversations/v3/deleted_copies.py``).

Then its time is cut out of the recording as the owner's own deletion would have done: no conversation shows it again,
and the purge erases a recording that shows nothing else. Metadata only: no transcript is decoded.

An owner who turned cloud sync off has given up the surely deleted part of it twice, and one with E2EE is shown none of
it again. That part does not wait for the end (``given_up``). Go does the same (``sessionprivacy/hidden_sound.go``).
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.account_cloud_sync import account_cloud_sync_setting
from database import (
    batch_go_privacy,
    batch_pipeline_waiting_sound,
    conversations_v3,
    legal_holds,
    timed_erasure_keeps,
)
from utils.conversations.lifecycle_clocks import utc
from utils.conversations.v3.deleted_copies import (
    GIVEN_UP,
    HIDDEN_SPANS,
    HIDDEN_UNTIL,
    HIDES_SPEECH,
    NOTHING_HIDDEN,
    SURE,
    cut_by_owner,
    ended_from_to,
    given_up_cuts,
    hidden_by,
    term_cut_already,
    term_cuts,
)

PAGE = 500
OWNERS = 100
# When what stops the end is asked about again.
LATER = timedelta(days=1)
# Go looks for words whose time is over every ten minutes, and erases them an hour late.
AFTER_GO = timedelta(hours=1)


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


def given_up(client: Any, now: datetime) -> list[tuple[str, str, bool]]:
    """Recordings with hidden speech that their owner gave up: owner, id, and whether that is all of it (E2EE).

    It reads every recording that waits, because an account's settings do not name them."""
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter(HIDDEN_UNTIL, '>', now))
        .order_by(HIDDEN_UNTIL)
        .select([HIDDEN_SPANS])
    )
    waiting: dict[str, list[tuple[str, bool]]] = {}
    for doc in query.stream():
        path = doc.reference.path.split('/')
        spans = (doc.to_dict() or {}).get(HIDDEN_SPANS)
        if spans and len(path) == 4 and path[0] == 'users':
            waiting.setdefault(path[1], []).append((path[3], any(span.get(SURE) for span in spans)))
    users = client.collection('users')
    found, uids = [], sorted(waiting)
    for at in range(0, len(uids), OWNERS):
        page = [users.document(uid) for uid in uids[at : at + OWNERS]]
        for owner in client.get_all(page, field_paths=['data_protection_level', 'private_cloud_sync_enabled']):
            account = owner.to_dict() or {}
            end_to_end = account.get('data_protection_level') == 'e2ee'
            if owner.exists and (end_to_end or not account_cloud_sync_setting(account)):
                uid = owner.reference.id
                found += [(uid, rid, end_to_end) for rid, sure in waiting[uid] if sure or end_to_end]
    return found


def end_given_up(client: Any, uid: str, rid: str, now: datetime, everything: bool) -> str:
    """Cut out what its owner gave up. The rest waits for its time. Returns what was done, for the counter."""
    ref = client.collection('users').document(uid).collection('conversations').document(rid)
    row = ref.get().to_dict() or {}
    if row.get('deleted') or not given_up_cuts(row, everything)[0]:
        return 'changed'
    try:
        legal_holds.assert_account_deletion_permitted(uid)
    except legal_holds.LegalHoldActive:
        return 'legal_hold'
    waits = _waits(client, uid, rid, row, True)

    @firestore.transactional
    def cut(tx: Any) -> str:
        row = ref.get(transaction=tx).to_dict() or {}
        cuts, left = given_up_cuts(row, everything)
        if row.get('deleted') or row.get('v3_pending') or not cuts or _opened(client, uid, tx, hidden_by(row)):
            return 'changed'  # The builder decides first, and the next look asks again.
        spans = [*(row.get('deleted_spans') or []), *cuts]
        if left:
            tx.update(ref, {'deleted_spans': spans, HIDDEN_SPANS: left})
            return 'given_up'
        # Cut, but erased only when it is finished and nothing of it waits any more: ``_end`` asks again.
        look_again = {HIDDEN_UNTIL: now + LATER} if _shows_nothing(row, cuts) else {}
        erase = waits is None and _erases(row, cuts)
        tx.update(
            ref,
            {
                'deleted_spans': spans,
                HIDES_SPEECH: False,
                **NOTHING_HIDDEN,
                **({'v3_audio_purge_pending': True} if erase else look_again),
            },
        )
        return 'given_up'

    return cut(client.transaction())


def end(client: Any, uid: str, rid: str, now: datetime) -> str:
    """Cut the hidden time out of one recording. Returns what was done, for the counter."""
    try:
        return _end(client, uid, rid, now)
    except Exception:
        # Not first in the queue again: it would hold up the others and fail every sweep.
        _put_off(client, uid, rid, now)
        raise


def _over(row: dict[str, Any], now: datetime) -> bool:
    until = utc(row.get(HIDDEN_UNTIL))
    return until is not None and until <= now


def _put_off(client: Any, uid: str, rid: str, now: datetime) -> None:
    ref = client.collection('users').document(uid).collection('conversations').document(rid)

    @firestore.transactional
    def later(tx: Any) -> None:
        if _over(ref.get(transaction=tx).to_dict() or {}, now):
            tx.update(ref, {HIDDEN_UNTIL: now + LATER})

    later(client.transaction())


def _why_kept(uid: str, row: dict[str, Any], now: datetime) -> str | None:
    """Why this account's speech stays although its time is over. The list of accounts stops timers, not their owners."""
    try:
        legal_holds.assert_account_deletion_permitted(uid)
    except legal_holds.LegalHoldActive:
        return 'legal_hold'
    return None if _all_given_up(row) else timed_erasure_keeps.why_kept(uid, now)


def _all_given_up(row: dict[str, Any]) -> bool:
    """Whether nothing here waits for a term: its owner gave up all that was hidden."""
    gone = term_cut_already(row)
    return bool(gone) and not row.get(HIDDEN_SPANS) and all(cut.get(GIVEN_UP) for cut in gone)


def _opened(client: Any, uid: str, tx: Any, marked: list[str]) -> bool:
    """Whether an operator opened one of the deletions behind the hidden speech, or it is there no more."""
    marks = client.collection('users').document(uid).collection('deleted_conversations')
    found = ((marks.document(mark).get(transaction=tx).to_dict() or {'late_sound_shown_at': True}) for mark in marked)
    return any(mark.get('late_sound_shown_at') for mark in found)


def _asked_again(row: dict[str, Any], go_until: datetime | None, now: datetime) -> datetime:
    """When only the recording is left to erase, every day: Go erases its part long before its end, once it learns that
    the owner gave it up."""
    return max(go_until, now + AFTER_GO) if go_until and row.get(HIDDEN_SPANS) else now + LATER


def _shows_nothing(row: dict[str, Any], cuts: list[Any]) -> bool:
    """Whether no conversation shows anything of a recording that the term cut. A move to v3 can still be undone."""
    return (
        bool(cuts or term_cut_already(row))
        and bool(row.get('recording'))
        and not row.get('claims')
        and not row.get('v3_backfill_run')
    )


def _erases(row: dict[str, Any], cuts: list[Any]) -> bool:
    """Whether the end of the term erases the whole recording. One that is not finished is looked at again."""
    return _shows_nothing(row, cuts) and row.get('status') == 'completed'


def _waits(client: Any, uid: str, rid: str, row: dict[str, Any], erases: bool) -> tuple[str, datetime | None] | None:
    """What the end of the term waits for, and until when if that is known.

    Go can have hidden other words of this time later. The cut would keep them from being brought back, and so would
    the erasure, which takes the recordings that were merged into this one too. The erasure also takes sound that
    nobody was shown yet, for example while it waits for the plan's allowance, and nobody deleted that.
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
    if go.until is not None:
        return 'go_waits', go.until + AFTER_GO
    if not erases:
        return None
    if held or go.sound_waits or batch_pipeline_waiting_sound.waits(client, uid, recordings, start, finish):
        return 'sound_waits', None
    return None


def _end(client: Any, uid: str, rid: str, now: datetime) -> str:
    ref = client.collection('users').document(uid).collection('conversations').document(rid)
    row = ref.get().to_dict() or {}
    kept = _why_kept(uid, row, now)
    waits, erases = None, False
    if not kept and not row.get('deleted') and _over(row, now) and (row.get(HIDDEN_SPANS) or term_cut_already(row)):
        erases = _erases(row, term_cuts(row))
        waits = _waits(client, uid, rid, row, erases)

    @firestore.transactional
    def cut(tx: Any) -> str:
        row = ref.get(transaction=tx).to_dict() or {}
        if not _over(row, now):
            return 'changed'
        if row.get('deleted'):
            # Erased, or merged: its words are in the other recording, which has a time of its own.
            tx.update(ref, NOTHING_HIDDEN)
            return 'changed'
        if kept:
            tx.update(ref, {HIDDEN_UNTIL: now + LATER})
            return kept
        if row.get('v3_pending') or _opened(client, uid, tx, hidden_by(row)):
            # The builder decides: the hidden speech may be shown again, and new speech of this recording not be shown yet.
            # The sweep wakes it when nobody else does.
            tx.update(
                ref,
                {
                    'v3_pending': True,
                    'v3_pending_since': row.get('v3_pending_since') or now,
                    HIDDEN_UNTIL: now + LATER,
                },
            )
            return 'pass_owed'
        if waits is not None:
            tx.update(ref, {HIDDEN_UNTIL: _asked_again(row, waits[1], now)})
            return waits[0]
        cuts = term_cuts(row)
        erase = _erases(row, cuts)
        if erase and not erases:
            # It showed something a moment ago, so nobody asked what of it still waits.
            tx.update(ref, {HIDDEN_UNTIL: now + LATER})
            return 'changed'
        look_again = {HIDDEN_UNTIL: now + LATER} if _shows_nothing(row, cuts) else {}
        tx.update(
            ref,
            {
                'deleted_spans': [*(row.get('deleted_spans') or []), *cuts],
                HIDES_SPEECH: False,
                **NOTHING_HIDDEN,
                **({'v3_audio_purge_pending': True} if erase else look_again),
            },
        )
        return 'erased' if erase else 'cut' if cuts else 'changed' if look_again else 'shown'

    return cut(client.transaction())


def erasure_waits(uid: str, rid: str, *, firestore_client: Any = None) -> bool:
    """Asked right before a recording is erased. Time has passed since its term ended: whatever would have put off the
    end then puts off the erasure now, for a day. Not an erasure that the owner's own deletion began."""
    client = firestore_client or conversations_v3.get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(rid)
    now = datetime.now(timezone.utc)

    def by_the_term(row: dict[str, Any]) -> bool:
        return bool(row.get('v3_audio_purge_pending') and term_cut_already(row) and not cut_by_owner(row))

    row = ref.get().to_dict() or {}
    if not by_the_term(row):
        return False
    if not _why_kept(uid, row, now) and _waits(client, uid, rid, row, True) is None:
        return False

    @firestore.transactional
    def later(tx: Any) -> bool:
        if not by_the_term(ref.get(transaction=tx).to_dict() or {}):
            return False
        # Not only a later look: sound that is sent to a recording with this bit is refused as deleted.
        tx.update(ref, {'v3_audio_purge_pending': False, HIDES_SPEECH: False, HIDDEN_UNTIL: now + LATER})
        return True

    return later(client.transaction())
