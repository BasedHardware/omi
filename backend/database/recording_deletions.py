"""What an owner's deletes still owe on a v3 recording, until its sound is erased.

Deleting a card releases its claim on the recording, but the sound can go only once the recording is finished
and no other card uses it. Two documents per recording under ``users/{uid}``, written in the commit that
releases the claim, keep that owed work (no words, no title, no index; the account wipe removes both):

``recording_deletions/{recording id}`` holds ``deletions``: per deleted card its id and ``seen``, the times at
which the recording had words inside the card when it was deleted, or None when they could not be read.
``recording_deletion_waits/{recording id}`` holds ``marked_at``. The v3 sweep lists these
(``utils/conversations/v3/deletion_finish.py``); one goes once nothing more can be done for its recording.

Only a delete the owner asked for writes them (``conversation_tombstones.OWNER_DELETED_FIELD``). A recording
whose cards were deleted before this existed has neither, so nothing here ever touches it.
"""

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from google.cloud import firestore

from database import conversations
from database.conversation_queue_flow import stage_conversation_flow
from database.conversation_tombstones import OWNER_DELETED_FIELD
from database.transcript_pointer import run_preloaded_transaction_with_contention_retry
from utils.observability.queue_flow_transaction import track_queue_transaction

logger = logging.getLogger(__name__)

DELETIONS = 'recording_deletions'
WAITS = 'recording_deletion_waits'
# A second transcription of the same sound moves words a little and fills short holes. Words this close to
# words the card had are the same speech; any others arrived later and the owner may never have seen them.
SEEN_REACH = timedelta(seconds=15)
# Far above any real recording. More would not fit beside the rest, so they count as unreadable.
MAX_SEEN = 2000
Interval = tuple[datetime, datetime]


def _user(client, uid):
    return client.collection('users').document(uid)


def _utc(value: Any) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError('not a stored time')
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def word_times(uid: str, row: Mapping[str, Any]) -> list[Interval]:
    """When each stored line was spoken, by the builder's clock (``outline.stretches``). Raises if unreadable."""
    segments = conversations.decode_transcript_segments_verified(
        uid, row.get('transcript_segments') or [], bool(row.get('transcript_segments_compressed'))
    )
    times = []
    for segment in segments:
        if str(segment.get('text') or '').strip():
            origin = _utc(row.get('started_at') or row.get('recorded_start'))
            start = float(segment.get('start') or 0)
            end = max(float(segment.get('end') or 0), start)
            times.append((origin + timedelta(seconds=start), origin + timedelta(seconds=end)))
    return sorted(times)


def merged(intervals: Iterable[Interval]) -> list[Interval]:
    joined: list[Interval] = []
    for start, end in sorted(intervals):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def _seen(uid, recording, spans) -> list[dict] | None:
    try:
        words = word_times(uid, recording)
        seen = merged(
            (max(low, start - SEEN_REACH), min(high, end + SEEN_REACH))
            for low, high in ((_utc(span['start']), _utc(span['end'])) for span in spans)
            for start, end in words
            if start < high and end > low
        )
    except Exception as error:
        # The delete itself must not fail. None says "not known", and the sweep then never erases on it.
        logger.warning('event=recording_deletion_seen outcome=unreadable exception_type=%s', type(error).__name__)
        return None
    return [{'start': start, 'end': end} for start, end in seen] if len(seen) <= MAX_SEEN else None


def by_owner(tombstone: Mapping[str, Any] | None) -> bool:
    return (tombstone or {}).get(OWNER_DELETED_FIELD) is True


def read(tx, client, uid, recording_ids) -> dict[str, list[dict]]:
    """The deletions already noted per recording; before the first write of the caller's transaction."""
    user = _user(client, uid)
    return {
        rid: list((user.collection(DELETIONS).document(rid).get(transaction=tx).to_dict() or {}).get('deletions') or [])
        for rid in recording_ids
    }


def note(tx, client, uid, rid, recording, conversation_id, spans, noted: list[dict]) -> None:
    """Note one owner delete in the commit that releases the card. A retried delete changes nothing."""
    if recording.get('v3_backfill_run') or any(d.get('conversation_id') == conversation_id for d in noted):
        return
    own = [span for span in spans if span.get('conversation_id') == conversation_id]
    entry = {'conversation_id': conversation_id, 'seen': _seen(uid, recording, own)}
    user = _user(client, uid)
    tx.set(user.collection(DELETIONS).document(rid), {'deletions': [*noted, entry]})
    tx.set(user.collection(WAITS).document(rid), {'marked_at': datetime.now(timezone.utc)})


def waits_page(limit: int, after=None, *, firestore_client) -> list:
    """One page of every owner's waiting recordings. No filter and no order but the name, so it needs no index."""
    query = firestore_client.collection_group(WAITS).limit(limit)
    return list((query.start_after(after) if after is not None else query).stream())


def settle(uid: str, rid: str, judge: Callable, *, firestore_client) -> Any:
    """Judge one waiting recording and act on it in one transaction; returns the judge's verdict, or None if gone.

    ``judge(row, changed_at, marked_at, deletions)`` answers a verdict with ``arm`` (owe the erasure of the
    sound), ``drop`` (stop looking) and ``forget`` (the noted deletions go too). ``row`` is None if it is gone.
    """
    client = firestore_client
    user = _user(client, uid)
    row_ref = user.collection('conversations').document(rid)
    wait_ref = user.collection(WAITS).document(rid)
    deletions_ref = user.collection(DELETIONS).document(rid)

    @track_queue_transaction(firestore.transactional)
    def settle_recording_deletion(tx):
        wait = wait_ref.get(transaction=tx)
        if not wait.exists:
            return None
        snapshot = row_ref.get(transaction=tx)
        deletions = read(tx, client, uid, [rid])[rid]
        row = snapshot.to_dict() if snapshot.exists else None
        verdict = judge(row, snapshot.update_time, (wait.to_dict() or {}).get('marked_at'), deletions)
        if verdict.arm and row is not None:
            patch: dict[str, Any] = {'v3_audio_purge_pending': True}
            if row.get('status') != 'completed' or row.get('v3_pending'):
                # Nobody finished this recording and it has been quiet for long: it ends here.
                patch.update({'status': 'completed', 'v3_pending': False, 'v3_pending_since': None})
                stage_conversation_flow(tx, row, patch)
            tx.update(row_ref, patch)
        if verdict.drop:
            tx.delete(wait_ref)
        if verdict.forget:
            tx.delete(deletions_ref)
        return verdict

    return run_preloaded_transaction_with_contention_retry(client, settle_recording_deletion)
