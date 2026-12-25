"""What an owner's deletes still owe on a v3 recording, until its sound is erased.

Deleting a card releases its claim on the recording, but the sound can go only once the recording is finished
and no other card uses it. Two documents per recording under ``users/{uid}``, written in the commit that
releases the claim, keep that owed work (no words, no title, no index; the account wipe removes both):

``recording_deletions/{recording id}`` holds ``deletions``: per deleted card its id and ``seen``, when the card
itself showed words of this recording and how much text, or None when that is not known.
``recording_deletion_waits/{recording id}`` holds ``marked_at``. The v3 sweep lists these
(``utils/conversations/v3/deletion_finish.py``); one goes once nothing more can be done for its recording.

Only a delete the owner asked for writes them (``conversation_tombstones.OWNER_DELETED_FIELD``). A recording
whose cards were deleted before this existed has neither, so nothing here ever touches it.
"""

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, NamedTuple

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.batch_census import JOB_STATES
from database import conversations, legal_holds, redis_db
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import PROJECTION_OBLIGATION_STATES
from database.capture_end import RECORDING_SESSIONS_COLLECTION
from database.conversation_queue_flow import stage_conversation_flow
from database.conversation_tombstones import OWNER_DELETED_FIELD
from database.mobile_late_marker import python_epoch
from database.transcript_pointer import run_preloaded_transaction_with_contention_retry
from utils.observability.queue_flow_transaction import track_queue_transaction
from utils.sync.capture_end import FIELD as CAPTURE_END

logger = logging.getLogger(__name__)

DELETIONS = 'recording_deletions'
WAITS = 'recording_deletion_waits'
TURN_KEY = 'conversations_v3:owner_deletions:after'
TURN_KEPT_SECONDS = 86400
# On a recording this module armed: ``conversations_v3.claim_audio_purge`` asks again before it closes it.
RECHECK_FIELD = 'v3_audio_purge_recheck'
# Far above any real recording. More would not fit beside the rest, so they count as unknown.
MAX_SEEN = 2000
# Units and holds in these states need no transcription any more. Every other state may still bring words.
SETTLED_JOBS = frozenset({'committed', 'provider_superseded', 'partial_retired'})
SETTLED_CAP_HOLDS = ('completed', 'purged', 'superseded', 'owner_cancelled')


class Line(NamedTuple):
    start: datetime
    end: datetime
    size: int  # Letters, digits and signs, without the spaces.
    id: str | None = None


def _user(client, uid):
    return client.collection('users').document(uid)


def _utc(value: Any) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError('not a stored time')
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def lines(uid: str, row: Mapping[str, Any]) -> list[Line]:
    """Each stored line of a card or a recording, by the builder's clock (``outline.stretches``). Raises if
    unreadable."""
    segments = conversations.decode_transcript_segments_verified(
        uid, row.get('transcript_segments') or [], bool(row.get('transcript_segments_compressed'))
    )
    spoken = []
    for segment in segments:
        if size := len(''.join(str(segment.get('text') or '').split())):
            origin = _utc(row.get('started_at') or row.get('recorded_start'))
            start = float(segment.get('start') or 0)
            end = max(float(segment.get('end') or 0), start)
            spoken.append(
                Line(origin + timedelta(seconds=start), origin + timedelta(seconds=end), size, segment.get('id'))
            )
    return sorted(spoken, key=lambda line: line[:3])


def shown(uid: str, card: Mapping[str, Any]) -> list[Line] | None:
    """What a card showed its owner at the delete, or None when that is not known."""
    try:
        # A locked card shows no words.
        return None if card.get('is_locked') else lines(uid, card) or None
    except Exception as error:
        # The delete itself must not fail. None says "not known", and the sweep then never erases on it.
        logger.warning('event=recording_deletion_seen outcome=unreadable exception_type=%s', type(error).__name__)
        return None


def _seen(uid: str, card: Mapping[str, Any], card_lines: list[Line] | None, recording) -> list[dict] | None:
    """The card's own lines of this recording; lines that overlap or touch are one entry, a gap is never closed."""
    if card_lines is None:
        return None
    recordings = {
        *(card.get('v3_recording_ids') or []),
        *(piece.get('recording_id') for piece in card.get('recording_pieces') or []),
    }
    if len(recordings) != 1:
        # A line keeps the id it has on its recording. Nothing else says which of them it came from.
        try:
            own = {line.id for line in lines(uid, recording) if line.id}
        except Exception as error:
            logger.warning('event=recording_deletion_seen outcome=unplaced exception_type=%s', type(error).__name__)
            return None
        card_lines = [line for line in card_lines if line.id in own]
    seen: list[dict] = []
    for line in card_lines:
        if seen and line.start <= seen[-1]['end']:
            seen[-1]['end'] = max(seen[-1]['end'], line.end)
            seen[-1]['size'] += line.size
        else:
            seen.append({'start': line.start, 'end': line.end, 'size': line.size})
    return seen if seen and len(seen) <= MAX_SEEN else None


def by_owner(tombstone: Mapping[str, Any] | None) -> bool:
    return (tombstone or {}).get(OWNER_DELETED_FIELD) is True


def read(tx, client, uid, recording_ids) -> dict[str, list[dict]]:
    """The deletions already noted per recording; before the first write of the caller's transaction."""
    user = _user(client, uid)
    return {
        rid: list((user.collection(DELETIONS).document(rid).get(transaction=tx).to_dict() or {}).get('deletions') or [])
        for rid in recording_ids
    }


def note(tx, client, uid, rid, recording, card, card_lines: list[Line] | None, noted: list[dict]) -> None:
    """Note one owner delete in the commit that releases the card. A retried delete changes nothing."""
    if recording.get('v3_backfill_run') or any(d.get('conversation_id') == card['id'] for d in noted):
        return
    entry = {'conversation_id': card['id'], 'seen': _seen(uid, card, card_lines, recording)}
    user = _user(client, uid)
    tx.set(user.collection(DELETIONS).document(rid), {'deletions': [*noted, entry]})
    tx.set(user.collection(WAITS).document(rid), {'marked_at': datetime.now(timezone.utc)})


def session_id(row: Mapping[str, Any]) -> str | None:
    """The phone's own id of this recording. Only its session document can say that the phone has nothing left."""
    value = (row.get('external_data') or {}).get('recording_session_id')
    return value if isinstance(value, str) and value and '/' not in value else None


def capture_end(tx, client, uid: str, rid: str, row: Mapping[str, Any]) -> dict | None:
    """The end the phone reported for exactly this recording (``database/capture_end.py``)."""
    session = session_id(row)
    if session is None:
        return None
    ref = _user(client, uid).collection(RECORDING_SESSIONS_COLLECTION).document(session)
    data = ref.get(transaction=tx).to_dict() or {}
    marker = data.get(CAPTURE_END)
    bound = data.get('uid') == uid and data.get('conversation_id') == rid
    return dict(marker) if bound and isinstance(marker, Mapping) else None


def owes_transcription(uid: str, namespace: str) -> bool:
    """Whether any piece of this owner's sound is still held, waiting or not transcribed.

    Asked per owner, because a held or waiting piece shows nowhere on its recording. An owner whose sound is
    transcribed by Go is answered yes: Go keeps its own lists.
    """
    client = get_data_plane_firestore_client()
    owner = privacy_owner_key(uid)
    if python_epoch(client.collection(f'{namespace}_owners').document(owner).get().to_dict() or {}) is None:
        return True
    mine = FieldFilter('owner_key', '==', owner)
    open_jobs = FieldFilter('state', 'in', [state for state in JOB_STATES if state not in SETTLED_JOBS])
    unplaced = FieldFilter('projection_state', 'in', list(PROJECTION_OBLIGATION_STATES))
    held = FieldFilter('state', 'not-in', list(SETTLED_CAP_HOLDS))
    for query in (
        client.collection(f'{namespace}_jobs').where(filter=mine).where(filter=open_jobs),
        client.collection(f'{namespace}_results').where(filter=mine).where(filter=unplaced),
        _user(client, uid).collection('stt_cap_holds').where(filter=held),
    ):
        if list(query.limit(1).stream()):
            return True
    return False


@redis_db.try_catch_decorator
def _turn() -> bytes | None:
    return redis_db.r.get(TURN_KEY)


def next_waits(limit: int, *, firestore_client) -> list:
    """The waits whose turn it is, over all owners: by name, on from where the last sweep stopped.

    The turn passes on before the first look, so a look that never ends cannot take every turn.
    """
    after = _turn()
    query = firestore_client.collection_group(WAITS).order_by('__name__')
    if after:
        query = query.start_after({'__name__': firestore_client.document(after.decode())})
    waits = list(query.limit(limit).stream())
    # A short page was the last one: the next sweep starts at the top again.
    save_turn(waits[-1].reference.path if len(waits) == limit else '')
    return waits


@redis_db.try_catch_decorator
def save_turn(after: str) -> None:
    """The next sweep goes on behind this wait. Without Redis every sweep starts at the top."""
    redis_db.r.set(TURN_KEY, after, ex=TURN_KEPT_SECONDS)


def settle(uid: str, rid: str, judge: Callable, *, firestore_client) -> Any:
    """Judge one waiting recording and act on it in one transaction; returns the judge's verdict, or None if gone.

    ``judge(row, changed_at, marked_at, deletions, end)`` answers a verdict with ``arm`` (owe the erasure of the
    sound), ``drop`` (stop looking) and ``forget`` (the noted deletions go too). ``row`` is None if it is gone.
    The legal hold is read in the same transaction: one that is placed meanwhile comes before it (and raises here)
    or after it (and stops the purge), never in between.
    """
    client = firestore_client
    user = _user(client, uid)
    row_ref = user.collection('conversations').document(rid)
    wait_ref = user.collection(WAITS).document(rid)
    deletions_ref = user.collection(DELETIONS).document(rid)

    @track_queue_transaction(firestore.transactional)
    def settle_recording_deletion(tx):
        hold = client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=tx)
        if (legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'):
            raise legal_holds.LegalHoldActive('the owner is under a legal hold')
        wait = wait_ref.get(transaction=tx)
        if not wait.exists:
            return None
        snapshot = row_ref.get(transaction=tx)
        deletions = read(tx, client, uid, [rid])[rid]
        row = snapshot.to_dict() if snapshot.exists else None
        end = capture_end(tx, client, uid, rid, row) if row else None
        verdict = judge(row, snapshot.update_time, (wait.to_dict() or {}).get('marked_at'), deletions, end)
        if verdict.arm and row is not None:
            patch: dict[str, Any] = {'v3_audio_purge_pending': True, RECHECK_FIELD: True}
            if row.get('status') != 'completed' or row.get('v3_pending'):
                # The phone closed this capture and nobody finished the recording: it ends here.
                patch.update({'status': 'completed', 'v3_pending': False, 'v3_pending_since': None})
                stage_conversation_flow(tx, row, patch)
            tx.update(row_ref, patch)
        if verdict.drop:
            tx.delete(wait_ref)
        if verdict.forget:
            tx.delete(deletions_ref)
        return verdict

    return run_preloaded_transaction_with_contention_retry(client, settle_recording_deletion)
