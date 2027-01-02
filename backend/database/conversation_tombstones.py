"""Content-free user deletion intent, independent of hard-delete/processing rollback."""

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import partial
from enum import Enum
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from typing import Any, Iterator, List, Optional, Sequence, Tuple
from uuid import uuid4

from google.api_core.exceptions import Aborted, FailedPrecondition, InvalidArgument, NotFound
from google.cloud import firestore

from config.conversation_purge_switches import review_history_enabled
from config.parked_conversations import parked_terminal_status_enabled
from database import _client, conversation_batch_purge_jobs
from database._client import db
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversation_merge_policy import TARGET_JOB, source_has_merge_receipt
from database.conversation_revisions import firestore_revision_datetime
from database.firestore_transaction_retry import (
    FirestoreContentionExhausted,
    run_with_transaction_contention_retry,
    transaction_with_safe_rollback,
)
from database.fsr_read_cache import cache_writer
from database import privacy_check_metrics as metrics
from database import live_privacy_lease
from database import recording_cuts
from database.privacy_negative_cache import decide

COLLECTION = 'deleted_conversations'
# True only if a person started the delete. Without it the voice samples taught from the conversation stay. False says
# that a delete left them, so a later tap can still take them. The marker of a merged source says nothing.
ERASES_VOICE_SAMPLES = 'erases_voice_samples'
# The delete checked a recording and no living conversation used it. Its erasure asks again.
UNUSED_RECORDING = 'recording_unused'
# On the mark of a merged source: the conversation that had its words, and that its owner deleted.
ERASED_WITH = 'erased_with'
# What a card's row says about the recordings it was cut from.
CARD_FIELDS = (
    'finished_at',
    'v3_derived',
    'v3_recording_ids',
    'recording_pieces',
    'v3_claims_transferred_to',
)
# Released apps stop reading after 30 s, and a delete can first wait 20 s for the account gate.
DELETE_ATTEMPTS = 12
DELETE_RETRY_SECONDS = 5.0


class ConversationDeleteTargetChanged(RuntimeError):
    """The conversation disappeared after the delete request observed it."""


class RecordingInUse(RuntimeError):
    """The ID names a recording whose words and audio belong to living conversations. There is nothing to delete."""


class ConversationRevisionChanged(RuntimeError):
    """No longer the live conversation the owner confirmed."""


class ConversationRevisionUnavailable(RuntimeError):
    """The authoritative Firestore revision could not be read."""


class DeleteAlreadyAccepted(RuntimeError):
    """This exact request already committed and needs no more foreground work."""


@dataclass(frozen=True)
class DeleteCondition:
    revision: datetime
    cascade: bool
    voice_samples: bool

    def receipt(self) -> dict[str, datetime | bool]:
        return {'revision': self.revision, 'cascade': self.cascade, 'voice_samples': self.voice_samples}


def _check_delete_condition(
    condition: DeleteCondition, snapshot: Any, row: dict[str, Any], marker: Any, *, owed: Any, held: bool = False
) -> None:
    """Check the current transaction's snapshot before following any sources, even on a retry."""
    if row.get('sync_merged_into') or source_has_merge_receipt(row):
        raise ConversationRevisionChanged
    if marker.exists:
        mark = marker.to_dict() or {}
        # The mark and hidden row committed together. A live reuse of the ID is never a replay.
        if (
            mark.get('conversation_id') != snapshot.id
            or mark.get('owner_delete') != condition.receipt()
            or mark.get('kept_by_merge')
            or mark.get('sync_merged_into')
            or (snapshot.exists and row.get('deleted') is not True)
        ):
            raise ConversationRevisionChanged
        if (
            not snapshot.exists
            or (owed is not None and owed.exists)
            or (held and not condition.cascade and mark.get('legal_hold_deferred') is True)
        ):
            raise DeleteAlreadyAccepted
        # No runner owns the rest, e.g. a non-cascade hold released during acceptance.
        # Continue under the original scope, without comparing to our own hide write.
        return
    if not snapshot.exists or row.get('deleted'):
        raise ConversationRevisionChanged
    revision = firestore_revision_datetime(getattr(snapshot, 'update_time', None))
    if revision is None:
        raise ConversationRevisionUnavailable
    if revision != condition.revision:
        raise ConversationRevisionChanged


class SourcesUndecided(RuntimeError):
    """It is not known yet whether a merged source goes with its conversation. Nothing was decided for it; repeat."""


class CleanupRefused(SourcesUndecided):
    """A bounded reason for a retained merge source."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__('merge audio in use')


class HeldMerge(SourcesUndecided):
    """A person can resume the merge while its sources stay claimed."""


class MergeDepthExceeded(SourcesUndecided):
    """The rest of the redirect chain is unknown."""


class RecordingCutOwed(RuntimeError):
    """The card is hidden, but one of its recordings is too full to take the cut. Nothing is erased yet."""


_DEFERRED_BATCH_PURGES: ContextVar[Optional[Tuple[str, List[str]]]] = ContextVar(
    'deferred_conversation_batch_purges', default=None
)


def source_list(value: Any) -> list[str]:
    from database.conversation_sources import names_a_document

    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(key, str) and names_a_document(key) for key in value):
        raise ConversationDeleteTargetChanged('invalid source list')
    return list(value)


def is_deleted(uid: str, conversation_id: str, *, live_only: bool = False) -> bool:
    """Inside ``live_privacy_lease.before_write()`` a live operation's socket lease may answer.

    Only a check made before a write opts in (SCA-3508 L1). A re-check after a write stays live.
    """
    metrics.called('tombstone')

    def live():
        return not metrics.read_snapshot(
            'tombstone', db.collection('users').document(uid).collection(COLLECTION).document(conversation_id), uid=uid
        ).exists

    def checked() -> bool:
        return bool(decide('tombstone', uid, db, conversation_id, live, 'tombstone_negative_cache'))

    if live_only:
        return not live()
    if not live_privacy_lease.before_write_active():
        return not checked()
    return not live_privacy_lease.consult(
        'tombstone',
        uid,
        db,
        'tombstone:' + conversation_id,
        checked,
        serve_allowed=live_privacy_lease.tombstones_serve(),
    )


def erases_voice_samples(uid: str, *marker_ids: str) -> Optional[bool]:
    """What these markers say: True if one takes the voice samples, False if one left them, None if none says.

    An unreadable marker raises, so nothing is erased.
    """
    markers = db.collection('users').document(uid).collection(COLLECTION)
    said = [(markers.document(i).get().to_dict() or {}).get(ERASES_VOICE_SAMPLES) for i in marker_ids]
    return next((answer for answer in (True, False) if any(value is answer for value in said)), None)


def left_voice_samples(uid: str, conversation_id: str) -> bool:
    """Whether a delete that no person started has removed this conversation, and not a merge."""
    return erases_voice_samples(uid, conversation_id) is False


@contextmanager
def defer_batch_purges(uid: str) -> Iterator[List[str]]:
    """Arm a durable purge obligation instead of running the purge inside ``record_deletion``.

    The per-conversation purge scans every batch-pipeline row the owner has, so
    its cost grows with account history (minutes for heavy owners). Inside this
    scope ``record_deletion`` writes the obligation in the same commit as the
    tombstone; the backend-sync reconciler owns dispatching it.
    """
    collected: List[str] = []
    token = _DEFERRED_BATCH_PURGES.set((uid, collected))
    try:
        yield collected
    finally:
        _DEFERRED_BATCH_PURGES.reset(token)


def deletion_metadata(conversation_id: str, row: dict, now: datetime) -> dict:
    """Keep the start bound for lost device matches, without copying donor IDs or content."""
    marker = {
        'conversation_id': conversation_id,
        'deleted_at': now,
        'created_at': row.get('created_at'),
        'started_at': row.get('started_at'),
    }
    # A manual merge names its sources in merge_metadata. Its own times come
    # from one source and cannot exclude the others.
    external = row.get('external_data')
    if row.get('sync_merged_from') or (isinstance(external, dict) and external.get('merge_metadata')):
        marker['has_merged_sources'] = True
    # Proves to the rollback of that merge that its own card was deleted, and not another recording with the ID.
    if row.get(TARGET_JOB):
        marker[TARGET_JOB] = row[TARGET_JOB]
    return marker


def _recording_at_delete(rid, recording, conversation_id, row):
    item = {'recording_id': rid, 'end': None, 'reason': 'unreadable'}
    try:
        if recording.get('recording') is not True:
            return item
        claims = recording.get('claims') or []
        own = [c.get('end') for c in claims if c['conversation_id'] == conversation_id]
        own = own or [row.get('finished_at')]
        if not all(isinstance(end, datetime) for end in own):
            return item
        item['end'] = max(own)
        lane = recording.get('record_lane_owner')
        evidence = recording.get('capture_evidence') or {}
        # A stored upload can stamp its own lane on a recording that is still live.
        live = lane == 'batch_live_v1' or recording.get('sync_live_target') is True or evidence.get('origin') == 'live'
        if any(not isinstance(c.get('start'), datetime) for c in claims):
            return item
        if not live:
            item['reason'] = 'file'
        else:
            others = [c.get('end') for c in claims if c['conversation_id'] != conversation_id]
            if all(isinstance(end, datetime) for end in others):
                item['reason'] = 'other_conversation' if any(end >= item['end'] for end in others) else None
    except Exception:
        pass
    return item


def recording_claimants(row):
    claims = row.get('claims')
    if claims is not None and not isinstance(claims, list):
        raise ValueError('unreadable claims')
    return list(dict.fromkeys(source_list([claim['conversation_id'] for claim in claims or []])))


def _tombstone_payload(
    conversation_id: str,
    row: dict,
    voice_samples_too: Optional[bool],
    *,
    kept_by_merge: bool = False,
    sources=(),
    unused_recording: bool = False,
    scope: Optional[str] = None,
) -> dict:
    # Store only identifiers, timing and deletion metadata.
    external = row.get('external_data') or {}
    payload = {
        **deletion_metadata(conversation_id, row, datetime.now(timezone.utc)),
        **({'kept_by_merge': True} if kept_by_merge else {}),
        'client_session_id': external.get('from_segments_client_session_id'),
        **({} if voice_samples_too is None else {ERASES_VOICE_SAMPLES: voice_samples_too}),
        **({UNUSED_RECORDING: True} if unused_recording else {}),
        **scope_fields(scope),
    }
    # The purge can run after removal of the recording. Keep only the identifiers needed to check its use.
    payload['recording_claimants'] = None
    try:
        claimants = recording_claimants(row)
        if len(claimants) <= 64:
            payload['recording_claimants'] = claimants
    except (KeyError, TypeError, ValueError, ConversationDeleteTargetChanged):
        pass
    try:
        if row.get('status') == 'in_progress' and not external.get('merge_metadata'):
            payload['open_at_delete'] = [
                _recording_at_delete(snap.reference.id, rec, conversation_id, row) for snap, rec in sources
            ]
    except Exception:
        pass  # Optional metadata must never prevent a delete.
    return payload


def hide_row(
    transaction: Any, conversation_ref: Any, row: dict, *, drop_content: bool = False, also: Optional[dict] = None
) -> None:
    """Every deletion commits this with its tombstone, so a read of the row alone is enough to hide it."""
    updates: dict[str, Any] = {**(also or {}), **({} if row.get('deleted') else {'deleted': True})}
    if row.get('status') == 'processing' and parked_terminal_status_enabled():
        updates['status'] = 'completed'
    if drop_content:
        from google.cloud import firestore

        updates['structured'] = firestore.DELETE_FIELD
        if not isinstance(row.get('transcript_segments'), dict):  # a dict lists the parts still to be erased
            updates['transcript_segments'] = firestore.DELETE_FIELD
    if updates:
        transaction.update(conversation_ref, updates)


def _keep_used_recording(
    transaction: Any, client: Any, uid: str, conversation_id: str, snapshot: Any, mark: Any, seen_open: bool
) -> bool:
    """Refuse to delete a recording by its own ID while a living conversation claims or lists it.

    What the person can see is always deleted: a conversation, or a recording in progress. Any other recording is
    never shown. A conversation's own row decides without a further read. The transaction that hides the row reads
    the answer, so a claim or a listing cannot appear in between. An ID without a row counts as used only on the
    lists that a later delete follows to the ID.

    True if this checked a recording and found no use. Only then does the erasure that follows ask again
    (``UNUSED_RECORDING``): any other accepted delete has already hidden the row and is finished.
    """
    row, marked = snapshot.to_dict() or {}, mark.to_dict() or {}
    if not row.get('recording') if snapshot.exists else mark.exists:
        return False
    if seen_open or row.get('status') == 'in_progress':
        return False
    by_merge = marked.get('sync_merged_into') or marked.get('kept_by_merge')
    if row.get('deleted') and mark.exists and not by_merge and not marked.get(UNUSED_RECORDING):
        return False
    from database.go_conversation_purge import merge_end
    from database.merged_sources import LISTS, NAMES, listed_by_a_living

    conversations = client.collection('users').document(uid).collection('conversations')

    def read(cid: str) -> dict:
        found = conversations.document(cid).get(field_paths=['deleted', 'sync_merged_into'], transaction=transaction)
        return {'deleted': False, **(found.to_dict() or {})} if found.exists else {}

    try:
        claimants = dict.fromkeys(recording_claimants(row))
        claimants.pop(conversation_id, None)
        ends = (merge_end(cid, read(cid), read, stop=conversation_id) for cid in claimants)
        used = any(end not in (None, conversation_id) for end in ends)
        lists = LISTS if snapshot.exists else NAMES
        used = used or listed_by_a_living(client, uid, conversation_id, conversation_id, transaction, lists)
    except (Aborted, SourcesUndecided):
        raise
    except Exception as error:
        raise SourcesUndecided(conversation_id) from error
    if used:
        raise RecordingInUse(conversation_id)
    return snapshot.exists


@cache_writer('tombstone_negative_cache')
def accept_deletion(
    uid: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
    legal_hold_deferred: bool = False,
    arm_erasure: bool = True,
    expected_exists: bool = False,
    seen_open: bool = False,
    voice_samples_too: Optional[bool] = False,
    condition: DeleteCondition | None = None,
    follows: Sequence[str] = (),
    owes: Optional['DeleteScope'] = None,
) -> None:
    """Accept a delete without the account gate: hide it now, owe its erasure durably.

    One transaction writes the tombstone (kept if a retry already wrote it), marks
    the row ``deleted`` so every product read drops it at once, blocks its interval
    of the recordings from vendors, and arms the erasure obligation; its runner performs
    the request's cascade under the gate, which also cuts the interval and arms the batch
    purge. Nothing is erased here. An active legal hold
    rejects the request as before; a hold placed after this commit stops the
    erasure and the conversation stays hidden but retained.

    ``legal_hold_deferred`` is the held-account path (P7 Decision 4: a hold
    blocks physical disposal, never product access): the caller has confirmed
    an active hold, so the delete is accepted, hidden and retained instead of
    rejected. The tombstone records it so release can account for it. With
    ``arm_erasure=False`` (a non-cascade delete) no cascade obligation is
    armed, because the runner's erasure is a cascade the user did not ask for.
    ``expected_exists`` ties a prior route observation to this transaction, so
    a concurrent backfill undo cannot turn a stale delete into a successful no-op.
    ``seen_open``: the request read the row while it was in progress, so the app showed it.
    ``voice_samples_too``: a person started this delete (``ERASES_VOICE_SAMPLES``). A later delete can add it. None if
    a merge removed the row, whose words and voices live on. The same goes for a row that a merge has taken over.
    ``follows``: the records of the delete that this one finishes. It covers what they say.
    ``owes``: what the armed erasure takes. Everything if not given. The runner of a smaller one has its own jobs.
    """
    from database._client import get_firestore_client
    from database.conversation_batch_purge_jobs import accept_fields, erasure_job_ref
    from database.go_conversation_purge import GO_SESSION_BINDING, UNRESOLVED_SOURCES, arm
    from database.legal_holds import assert_account_deletion_permitted

    if not legal_hold_deferred:
        assert_account_deletion_permitted(uid)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    conversation_ref = user.collection('conversations').document(conversation_id)
    tombstone_ref = user.collection(COLLECTION).document(conversation_id)
    owes = owes or DeleteScope.EVERYTHING
    obligation_ref = erasure_job_ref(client, uid, conversation_id, collection=owes.collection)
    armed_scope = owes if arm_erasure else DeleteScope.CONVERSATION
    scope = recorded_scope(client, uid, *follows) if follows else armed_scope.value

    def body(transaction, write_recordings):
        row_snapshot = conversation_ref.get(
            field_paths=[
                'external_data',
                'created_at',
                'started_at',
                'deleted',
                'sync_merged_from',
                'sync_merged_into',
                UNRESOLVED_SOURCES,
                'transcript_corrections_moved_to',
                'status',
                TARGET_JOB,
                GO_SESSION_BINDING,
                'recording',
                'claims',
                *CARD_FIELDS,
            ],
            transaction=transaction,
        )
        # If undo removed or a concurrent merge absorbed a row this request already
        # observed, refuse to tombstone or erase a redirect donor.
        if (
            condition is None
            and expected_exists
            and (not row_snapshot.exists or (row_snapshot.to_dict() or {}).get('sync_merged_into'))
        ):
            raise ConversationDeleteTargetChanged(conversation_id)
        records = [tombstone_ref] + ([obligation_ref] if arm_erasure or legal_hold_deferred else [])
        stored = {snapshot.id: snapshot for snapshot in client.get_all(records, transaction=transaction)}
        tombstone = stored[tombstone_ref.id]
        tombstone_exists = tombstone.exists
        owed = stored[obligation_ref.id] if arm_erasure else None
        # A held non-cascade delete arms nothing, but an obligation an earlier accept armed still erases it.
        prior_owed = legal_hold_deferred and not arm_erasure and stored[obligation_ref.id].exists
        row = (row_snapshot.to_dict() or {}) if row_snapshot.exists else {}
        if condition is not None:
            _check_delete_condition(condition, row_snapshot, row, tombstone, owed=owed, held=legal_hold_deferred)
        unused = _keep_used_recording(transaction, client, uid, conversation_id, row_snapshot, tombstone, seen_open)
        voices_too = (
            None if source_has_merge_receipt(row) else voice_samples_too
        )  # The merge may be newer than the request.
        # Merge donors are read now, while the row exists: their canonical audio is erased with it.
        # A retry after the row is gone keeps the donors an earlier acceptance recorded.
        sources = (
            source_list((owed.to_dict() or {}).get('audio_source_ids')) if owed is not None and owed.exists else []
        )
        for source in source_list(row.get('sync_merged_from')) + source_list(row.get(UNRESOLVED_SOURCES)):
            if source and source != conversation_id and source not in sources:
                sources.append(source)
        # A hold can still land after this commit, so the cut waits for the erasure's own gate.
        seen = []
        blocked = (
            _plan_recordings(client, uid, conversation_id, row, cut=False, sources=seen) if write_recordings else []
        )
        exclude_history = scope not in SCOPES[1:] or _history_excluded(
            row, tombstone.to_dict() if tombstone.exists else None
        )
        if not tombstone_exists:
            payload = _tombstone_payload(
                conversation_id, row, voices_too, sources=seen, unused_recording=unused, scope=scope
            )
            payload['review_history_excluded'] = exclude_history
            # Only a new request can opt into tracing recordings. Retries have no stable tap identifier.
            if voices_too and expected_exists and not row.get('deleted'):
                payload['voice_sources'] = True
                payload['voice_scope'] = armed_scope.value
            if condition is not None:
                payload['owner_delete'] = condition.receipt()
            if legal_hold_deferred:
                payload['legal_hold_deferred'] = True
                payload['erasure_armed'] = arm_erasure or prior_owed
            transaction.create(tombstone_ref, payload)
        else:
            existing = tombstone.to_dict() or {}
            added: dict[str, Any] = scope_fields(scope, existing)
            if existing.get('review_history_excluded') is not exclude_history:
                added['review_history_excluded'] = exclude_history
            if voices_too:
                added[ERASES_VOICE_SAMPLES] = True
            if unused:
                added[UNUSED_RECORDING] = True
            if legal_hold_deferred:
                # A held retry (or a cascade after a held non-cascade delete) must stay
                # visible to release follow-up, and armed erasure is never un-armed.
                armed = existing.get('erasure_armed') is True or arm_erasure or prior_owed
                added.update(legal_hold_deferred=True, erasure_armed=armed)
            if any(existing.get(field) is not value for field, value in added.items()):
                transaction.update(tombstone_ref, added)
        if row_snapshot.exists:
            hide_row(transaction, conversation_ref, row)
        _write_recordings(transaction, client, blocked)
        if owed is None:
            return
        arm(transaction, client, uid, conversation_id, row, owner_deleted=True)
        owed_fields = accept_fields(uid, conversation_id, audio_source_ids=sources)
        if not write_recordings:
            owed_fields['recording_cut_owed'] = True
        elif owed.exists and (owed.to_dict() or {}).get('recording_cut_owed'):
            owed_fields['recording_cut_owed'] = firestore.DELETE_FIELD
        if owes is DeleteScope.WITH_MEMORIES:
            owed_fields['retract_memories'] = True
        if owed.exists:
            # The acceptance owes a full cascade. An earlier response-time audio purge cannot settle it.
            owed_fields['audio_purge_revision'] = None
            if 'accepted_at' in (owed.to_dict() or {}):
                del owed_fields['accepted_at']
            transaction.update(obligation_ref, owed_fields)  # generation/attempts/lease survive a re-accept
        else:
            transaction.set(obligation_ref, owed_fields)
            stage_queue_rows(transaction, 'conversation_erasure', 'in')

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.USER_DELETE):
        _commit_delete(client, body, path='accept')


def clear_legal_hold_deferral(uid: str, conversation_id: str, *, firestore_client: Any = None) -> None:
    """The held accept fell through to a normal delete: release follow-up no longer owes it."""
    from database._client import get_firestore_client

    client = firestore_client if firestore_client is not None else get_firestore_client()
    tombstone_ref = client.collection('users').document(uid).collection(COLLECTION).document(conversation_id)
    try:
        tombstone_ref.update({'legal_hold_deferred': False})
    except NotFound:
        pass  # Gone already (an account wipe or another delete): nothing left to reconcile.


def marked_by_merge(uid: str, conversation_id: str) -> bool:
    """A merge removed this card with the one that had absorbed it. The owner did not delete it."""
    mark = db.collection('users').document(uid).collection(COLLECTION).document(conversation_id).get()
    return bool((mark.to_dict() or {}).get('sync_merged_into'))


def deletion_of(client: Any, uid: str, conversation_id: str, *, transaction: Any = None) -> dict | None:
    """The mark of the owner's delete, read live. None without one, or if a merge removed the card."""
    mark = history_marker(client, uid, conversation_id, transaction=transaction)
    return None if mark and marked_as_merge(mark) else mark


def marked_as_merge(mark: dict) -> bool:
    return bool(mark.get('sync_merged_into') or mark.get('kept_by_merge'))


def history_marker(client: Any, uid: str, conversation_id: str, *, transaction: Any = None) -> dict | None:
    # Distinguish a merge from a missing record.
    ref = client.collection('users').document(uid).collection(COLLECTION).document(conversation_id)
    snapshot = ref.get(transaction=transaction)
    return (snapshot.to_dict() or {}) if snapshot.exists else None


def defer_audio_erasure(uid: str, conversation_id: str, *, source_ids: List[str]) -> None:
    """Record an audio cleanup blocked by a hold after the conversation was deleted."""
    from database._client import get_firestore_client
    from database.conversation_batch_purge_jobs import accept_fields, erasure_job_ref

    client = get_firestore_client()
    tombstone_ref = client.collection('users').document(uid).collection(COLLECTION).document(conversation_id)
    obligation_ref = erasure_job_ref(client, uid, conversation_id)

    def body(transaction):
        # An account wipe supersedes conversation cleanup. Do not restore a removed tombstone.
        if not tombstone_ref.get(transaction=transaction).exists:
            return
        owed = obligation_ref.get(transaction=transaction).to_dict() or {}
        prior_sources = source_list(owed.get('audio_source_ids'))
        sources = list(dict.fromkeys(prior_sources + source_list(source_ids)))
        transaction.update(tombstone_ref, {'legal_hold_deferred': True, 'erasure_armed': True})
        fields = accept_fields(uid, conversation_id, audio_source_ids=sources)
        fields['audio_purge_revision'] = None
        if 'accepted_at' in owed:
            del fields['accepted_at']
        if not owed:
            stage_queue_rows(transaction, 'conversation_erasure', 'in')
        transaction.set(obligation_ref, fields, merge=True)

    _in_transaction(client, body)


def owe_audio_purge(uid: str, conversation_id: str, *, source_ids: List[str], due_in_seconds: int) -> str | None:
    """Owe a delete's audio purge before the delete is acknowledged.

    A lost worker or a failed purge leaves it to the erasure runner. Only an audio
    obligation gets a revision that the response-time purge is allowed to settle.
    """
    from database._client import get_firestore_client
    from database.conversation_batch_purge_jobs import accept_fields, erasure_job_ref

    client = get_firestore_client()
    obligation_ref = erasure_job_ref(client, uid, conversation_id)
    revision = uuid4().hex

    def body(transaction):
        owed = obligation_ref.get(transaction=transaction).to_dict() or {}
        prior_sources = source_list(owed.get('audio_source_ids'))
        fields = accept_fields(
            uid, conversation_id, audio_source_ids=list(dict.fromkeys(prior_sources + source_list(source_ids)))
        )
        can_settle = not owed or owed.get('audio_purge_revision') is not None
        if can_settle:
            fields['audio_purge_revision'] = revision
        if owed.get('due_at') is None:
            fields['due_at'] += timedelta(seconds=due_in_seconds)
        else:
            del fields['due_at']  # an earlier arm keeps its schedule
        if 'accepted_at' in owed:
            del fields['accepted_at']
        if not owed:
            stage_queue_rows(transaction, 'conversation_erasure', 'in')
        transaction.set(obligation_ref, fields, merge=True)
        return revision if can_settle else None

    return _in_transaction(client, body)


def settle_audio_purge(uid: str, conversation_id: str, *, revision: str, source_ids: List[str]) -> bool:
    """Retire the arm ``owe_audio_purge`` wrote once its purge succeeded; a later, wider or running arm stays owed."""
    from database._client import get_firestore_client
    from database.conversation_batch_purge_jobs import erasure_job_ref

    client = get_firestore_client()
    obligation_ref = erasure_job_ref(client, uid, conversation_id)

    def body(transaction):
        snapshot = obligation_ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        owed = snapshot.to_dict() or {}
        lease_until = owed.get('lease_until')
        if owed.get('audio_purge_revision') != revision or (
            lease_until is not None and lease_until > datetime.now(timezone.utc)
        ):
            return False
        if not set(source_list(owed.get('audio_source_ids'))) <= set(source_ids):
            return False
        if (review_history_enabled() and owed.get('review_history_cursor')) or _voice_pending(
            transaction, client, uid, conversation_id
        ):
            return False
        stage_queue_rows(
            transaction,
            'conversation_erasure',
            'done',
            accepted_at=getattr(snapshot, 'create_time', None),
            disposition='deleted',
        )
        transaction.delete(obligation_ref)
        return True

    return _in_transaction(client, body)


class DeleteScope(Enum):
    """What the owner's delete erases besides the conversation, its audio and its pictures."""

    EVERYTHING = 'everything'  # memories and tasks
    WITH_MEMORIES = 'with_memories'  # the developer API's cascade keeps the tasks
    CONVERSATION = 'conversation'

    @property
    def collection(self) -> str:
        from database.conversation_batch_purge_jobs import ERASURE_COLLECTION, PARTIAL_ERASURE_COLLECTION

        return ERASURE_COLLECTION if self is DeleteScope.EVERYTHING else PARTIAL_ERASURE_COLLECTION


# What the delete covers, written with the record. A repeat only widens it. A record without it does not tell.
DELETE_SCOPE = 'delete_scope'
NOT_BY_PERSON = 'not_by_person'
SCOPES = (
    NOT_BY_PERSON,
    DeleteScope.CONVERSATION.value,
    DeleteScope.WITH_MEMORIES.value,
    DeleteScope.EVERYTHING.value,
)


def scope_fields(scope: Any, record: Optional[dict] = None) -> dict[str, str]:
    """``delete_scope`` for a new record, or for ``record`` if that widens it.

    A record that does not say can already stand for the widest delete, so only that one can be added to it.
    """
    if scope not in SCOPES:
        return {}
    if record is not None:
        said = record.get(DELETE_SCOPE)
        if SCOPES.index(scope) <= (SCOPES.index(said) if said in SCOPES else len(SCOPES) - 2):
            return {}
    return {DELETE_SCOPE: scope}


def recorded_scope(client: Any, uid: str, *marker_ids: str) -> Optional[str]:
    """The widest scope that these records say. None if one does not say and could be wider."""
    markers = client.collection('users').document(uid).collection(COLLECTION)
    found = [snapshot.to_dict() or {} for i in marker_ids if (snapshot := markers.document(i).get()).exists]
    said = {mark.get(DELETE_SCOPE) for mark in found}
    widest = next((scope for scope in reversed(SCOPES) if scope in said), None)
    return widest if widest == SCOPES[-1] or said <= set(SCOPES) else None


def owner_scope(uid: str, conversation_id: str, *, firestore_client: Any = None) -> Optional[DeleteScope]:
    """What the owner's delete of this conversation covers: the wider of what its record says and what it still owes.

    A server from before ``DELETE_SCOPE`` can add an erasure and leave the record as it is. Once a full one is done,
    an older record can still show it: only the app's cascade takes the voice samples.
    None if nothing tells, or if no person deleted it.
    """
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    ref = client.collection('users').document(uid).collection(COLLECTION).document(conversation_id)
    return _scope_of(client, uid, conversation_id, ref.get().to_dict() or {})


def _scope_of(client: Any, uid: str, conversation_id: str, mark: dict) -> Optional[DeleteScope]:
    from database.conversation_batch_purge_jobs import erasure_job_ref

    said = next((scope for scope in DeleteScope if scope.value == mark.get(DELETE_SCOPE)), None)
    if said is DeleteScope.EVERYTHING:
        return said
    if mark.get(ERASES_VOICE_SAMPLES) is True or (mark.get('owner_delete') or {}).get('cascade') is True:
        return DeleteScope.EVERYTHING
    if erasure_job_ref(client, uid, conversation_id).get().exists:
        return DeleteScope.EVERYTHING
    if said is DeleteScope.WITH_MEMORIES:
        return said
    partial = erasure_job_ref(client, uid, conversation_id, collection=DeleteScope.CONVERSATION.collection).get()
    if not partial.exists:
        return said
    retracts = (partial.to_dict() or {}).get('retract_memories') is True
    return DeleteScope.WITH_MEMORIES if retracts else DeleteScope.CONVERSATION


def adds_to_delete(uid: str, conversation_id: str, scope: DeleteScope, *, firestore_client: Any = None) -> bool:
    """Whether a delete of this scope covers more than the one that is on record. A merge's removal is no delete."""
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    mark = deletion_of(client, uid, conversation_id)
    if mark is None:
        return False
    known = _scope_of(client, uid, conversation_id, mark)
    if known is None:  # An old mark of a merge looks like that of a delete, unless it has one of these.
        from database.go_conversation_purge import ERASED_WITH

        return any(field in mark for field in (ERASES_VOICE_SAMPLES, ERASED_WITH, 'erasure_armed'))
    return SCOPES.index(scope.value) > SCOPES.index(known.value)


def check_delete_replay(
    uid: str, conversation_id: str, condition: DeleteCondition, *, firestore_client: Any = None
) -> None:
    """A lost 204 can be answered even while the erasure worker holds the account gate.

    Only called after observing a marker. Unfinished work still goes through the normal
    gates and checks the same condition again in its write transaction.
    """
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    user = client.collection('users').document(uid)
    scope = DeleteScope.EVERYTHING if condition.cascade else DeleteScope.CONVERSATION
    ref = user.collection('conversations').document(conversation_id)
    owed_ref = conversation_batch_purge_jobs.erasure_job_ref(client, uid, conversation_id, collection=scope.collection)

    def body(transaction: Any) -> None:
        snapshot = ref.get(
            field_paths=['deleted', 'sync_merged_into', 'transcript_corrections_moved_to'], transaction=transaction
        )
        marker = user.collection(COLLECTION).document(conversation_id).get(transaction=transaction)
        if not marker.exists:
            raise ConversationRevisionChanged
        owed = owed_ref.get(transaction=transaction) if snapshot.exists else None
        _check_delete_condition(condition, snapshot, snapshot.to_dict() or {}, marker, owed=owed)

    _commit_bounded(client, body, path='replay')


def _owe_rest(
    transaction: Any,
    ref: Any,
    owed: Any,
    uid: str,
    conversation_id: str,
    sources: list[str],
    scope: DeleteScope,
    *,
    voice_pending: bool = False,
    recording_cut_owed: bool = False,
) -> None:
    from database.conversation_batch_purge_jobs import INTERRUPTED_DELETE_SECONDS, accept_fields

    prior = (owed.to_dict() or {}) if owed.exists else {}
    known = source_list(prior.get('audio_source_ids'))
    sources = list(dict.fromkeys(known + [source for source in sources if source != conversation_id]))
    fields: dict[str, Any] = {}
    if not owed.exists:
        fields = accept_fields(uid, conversation_id, audio_source_ids=sources)
        fields['due_at'] += timedelta(seconds=INTERRUPTED_DELETE_SECONDS)
        if scope is DeleteScope.EVERYTHING and not voice_pending:
            # The purge owed before the 204 takes this arm over and retires it (``owe_audio_purge``).
            fields['audio_purge_revision'] = uuid4().hex
        stage_queue_rows(transaction, 'conversation_erasure', 'in')
    elif sources != known:
        fields['audio_source_ids'] = sources
    if recording_cut_owed:
        fields['recording_cut_owed'] = True
    elif prior.get('recording_cut_owed'):
        fields['recording_cut_owed'] = firestore.DELETE_FIELD
    if voice_pending:
        if scope is DeleteScope.EVERYTHING:
            fields['audio_purge_revision'] = None
        if (prior.get('review_history_cursor') or {}).get('resume_at') and prior.get('due_at'):
            retry = datetime.now(timezone.utc) + timedelta(seconds=INTERRUPTED_DELETE_SECONDS)
            if prior['due_at'] > retry:
                fields['due_at'] = retry
    if scope is DeleteScope.WITH_MEMORIES and prior.get('retract_memories') is not True:
        fields['retract_memories'] = True
    if fields:
        transaction.set(ref, fields, merge=True)


def _voice_pending(transaction: Any, client: Any, uid: str, conversation_id: str) -> bool:
    marker = client.collection('users').document(uid).collection(COLLECTION).document(conversation_id)
    return bool((marker.get(transaction=transaction).to_dict() or {}).get('voice_pending'))


def _history_excluded(row: dict, mark: dict | None) -> bool:
    """Widening a maintenance fence or naming a missing merge donor cannot establish Review ownership."""
    if source_has_merge_receipt(row) or row.get('sync_merged_into'):
        return True
    if mark is None:
        return not row
    # Widening an older deletion must never certify a missing parent retroactively.
    return (
        mark.get('review_history_excluded') is not False
        or bool(mark.get('kept_by_merge') or mark.get('sync_merged_into'))
        or mark.get(DELETE_SCOPE) not in SCOPES[1:]
    )


def covers_history(mark: dict | None, conversation_id: str, scope: DeleteScope) -> bool:
    """A job cannot confer delete authority on a merge or an unclassified marker."""
    if (
        not mark
        or mark.get('conversation_id', conversation_id) != conversation_id
        or mark.get('review_history_excluded') is not False
        or mark.get('kept_by_merge')
        or mark.get('sync_merged_into')
    ):
        return False
    if scope not in (DeleteScope.EVERYTHING, DeleteScope.WITH_MEMORIES):
        return False
    said = mark.get(DELETE_SCOPE)
    return said == DeleteScope.EVERYTHING.value or (scope is DeleteScope.WITH_MEMORIES and said == scope.value)


def save_history_cursor(
    uid: str, conversation_id: str, scope: DeleteScope, cursor: dict | None, *, observed: dict
) -> None:
    """The job that read this page owns its progress, even if a wider job now exists."""
    ref = conversation_batch_purge_jobs.erasure_job_ref(db, uid, conversation_id, collection=scope.collection)

    def body(transaction):
        mark = deletion_of(db, uid, conversation_id, transaction=transaction)
        owed = ref.get(transaction=transaction)
        current = owed.to_dict() or {}
        if not covers_history(mark, conversation_id, scope):
            raise SourcesUndecided(conversation_id)
        if any(current.get(key) != observed.get(key) for key in ('run_token', 'accepted_at', 'review_history_cursor')):
            raise SourcesUndecided(conversation_id)
        if cursor is None:
            transaction.update(ref, {'review_history_cursor': firestore.DELETE_FIELD})
        else:
            _owe_rest(transaction, ref, owed, uid, conversation_id, [], scope)
            fields: dict[str, Any] = {'review_history_cursor': cursor or {'collection': 0}}
            if cursor.get('resume_at') and not current.get('run_token') and not (mark or {}).get('voice_pending'):
                fields['due_at'] = cursor['resume_at']
            transaction.update(ref, fields)

    _in_transaction(db, body)


def save_voice_pending(client: Any, uid: str, conversation_id: str, pending: list[str], previous: list[str]) -> None:
    """Keep undecided sources and their scoped retry together, even when the request ran inline."""
    marker = client.collection('users').document(uid).collection(COLLECTION).document(conversation_id)

    def body(transaction):
        mark = marker.get(transaction=transaction).to_dict() or {}
        if not mark:
            return  # Account erasure supersedes this work.
        # Another pass can add sources while this one checks the recordings.
        added = [key for key in mark.get('voice_pending') or [] if key not in previous]
        remaining = list(dict.fromkeys(pending + added))
        if remaining:
            recorded = mark.get('voice_scope')
            scope = next((item for item in DeleteScope if item.value == recorded), DeleteScope.CONVERSATION)
            ref = conversation_batch_purge_jobs.erasure_job_ref(
                client, uid, conversation_id, collection=scope.collection
            )
            owed = ref.get(transaction=transaction)
            if 'voice_scope' not in mark and not owed.exists:
                # Earlier markers can have a cascade in flight. Never infer a new cascade from them.
                full = conversation_batch_purge_jobs.erasure_job_ref(client, uid, conversation_id)
                existing = full.get(transaction=transaction)
                if existing.exists:
                    ref, owed, scope = full, existing, DeleteScope.EVERYTHING
            _owe_rest(transaction, ref, owed, uid, conversation_id, [], scope, voice_pending=True)
        transaction.update(marker, {'voice_pending': remaining or firestore.DELETE_FIELD})

    _in_transaction(client, body)


def settle_partial_erasure(uid: str, conversation_id: str, *, scope: DeleteScope) -> bool:
    """The request erased all it owed: retire its obligation. A wider or running one stays owed."""
    from database.conversation_batch_purge_jobs import erasure_job_ref, lease_held

    owed_ref = erasure_job_ref(db, uid, conversation_id, collection=scope.collection)

    def body(transaction):
        snapshot = owed_ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        owed = snapshot.to_dict() or {}
        if lease_held(owed) or (owed.get('retract_memories') is True and scope is not DeleteScope.WITH_MEMORIES):
            return False
        if (review_history_enabled() and owed.get('review_history_cursor')) or _voice_pending(
            transaction, db, uid, conversation_id
        ):
            return False
        stage_queue_rows(
            transaction,
            'conversation_erasure',
            'done',
            accepted_at=getattr(snapshot, 'create_time', None),
            disposition='deleted',
        )
        transaction.delete(owed_ref)
        return True

    return _in_transaction(db, body)


def _in_transaction(client: Any, body: Any) -> Any:
    from google.cloud import firestore

    @track_queue_transaction(firestore.transactional)
    def run(transaction):
        return body(transaction)

    return run(transaction_with_safe_rollback(client.transaction()))


def _is_card(row: dict) -> bool:
    return bool(row.get('v3_derived') or row.get('recording_pieces'))


def _plan_recordings(client: Any, uid: str, conversation_id: str, row: dict, *, cut: bool, sources) -> list:
    """What a delete writes to the card's recordings: their cut, or only a block on vendor sends."""
    if not _is_card(row):
        return []
    plan = recording_cuts.plan_cut if cut else recording_cuts.plan_send_block
    return plan(client, uid, conversation_id, row, sources=sources)


def _write_recordings(transaction: Any, client: Any, writes: list) -> None:
    for reference, patch, version in writes:
        if version is None:
            transaction.update(reference, patch)
        else:
            transaction.update(reference, patch, option=client.write_option(last_update_time=version))


def _held(transaction: Any, client: Any, uid: str) -> bool:
    """Read in the delete's own transaction, so a hold placed meanwhile conflicts with it."""
    from database.legal_holds import LEGAL_HOLDS_COLLECTION, validate_legal_hold_snapshot

    hold = validate_legal_hold_snapshot(
        client.collection(LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=transaction)
    )
    return hold is not None and hold['active'] is True


def _is_full(error: Exception) -> bool:
    from database._client import is_document_size_limit_error

    return is_document_size_limit_error(error)


def _commit_delete(client: Any, body: Any, *, path: str) -> Optional[Exception]:
    """Commit ``body(transaction, write_recordings)``. Returns why the recordings could not be written, if so.

    A recording at the document size limit has no room for its part. The card must still
    disappear for the person, so the rest commits without it.
    """
    try:
        _commit_bounded(client, lambda transaction: body(transaction, True), path=path)
    except InvalidArgument as error:
        if not _is_full(error):
            raise
        _commit_bounded(client, lambda transaction: body(transaction, False), path=path)
        return error
    return None


def _commit_bounded(client: Any, body: Any, *, path: str) -> None:
    """Commit a delete whole or not at all, within a bounded share of its request.

    The recordings it cuts can be live. Their writer never waits for the delete: when
    speech lands first, the delete starts over. A refused delete wrote nothing, so the
    caller's retry is the whole delete again.
    """
    from database.legal_holds import LegalHoldActive, LegalHoldAuthorityUnavailable

    deadline = time.monotonic() + DELETE_RETRY_SECONDS
    runs = 0

    def counted(transaction):
        nonlocal runs
        if runs and time.monotonic() >= deadline:
            # The SDK repeats a lost commit on its own and knows no deadline.
            raise FirestoreContentionExhausted('conversation delete', reason='deadline_exhausted')
        runs += 1
        return body(transaction)

    def attempt(_):
        try:
            return _in_transaction(client, counted)
        except (FailedPrecondition, NotFound) as error:
            # The recording changed, or was erased, after this delete read it.
            raise Aborted('recording_changed') from error

    outcome = 'failed'
    try:
        run_with_transaction_contention_retry(
            lambda: None,
            attempt,
            operation_name='conversation_delete',
            max_attempts=DELETE_ATTEMPTS,
            deadline=deadline,
            reserve_retry_time=False,
        )
        outcome = 'committed'
    except FirestoreContentionExhausted:
        outcome = 'refused'
        raise
    except ConversationRevisionChanged:
        outcome = 'revision_changed'
        raise
    except DeleteAlreadyAccepted:
        outcome = 'already_accepted'
        raise
    except (LegalHoldActive, LegalHoldAuthorityUnavailable):
        outcome = 'held'
        raise
    except InvalidArgument as error:
        if _is_full(error):
            outcome = 'recording_full'
        raise
    finally:
        metrics.DELETE_COMMITS.labels(path, outcome).inc()
        metrics.DELETE_CONFLICTS.labels(path).inc(max(runs - 1, 0))


@cache_writer('tombstone_negative_cache')
def record_deletion(
    uid: str,
    conversation_id: str,
    *,
    expected_exists: bool = False,
    seen_open: bool = False,
    voice_samples_too: Optional[bool] = False,
    owes: DeleteScope | None = None,
    kept_by_merge: bool = False,
    condition: DeleteCondition | None = None,
) -> frozenset[str]:
    """Commit the intent of a delete whose caller erases the conversation next.

    One transaction writes the tombstone, hides the row and arms the obligations, so a caller
    that stops at any later step leaves a hidden conversation and a delete that can be repeated.
    Returns the source ids from the snapshot that committed the deletion. ``kept_by_merge`` is a
    merge that removes a source, not its owner: Go keeps the audio for the merged conversation.

    ``voice_samples_too`` and ``seen_open`` as in ``accept_deletion``. ``kept_by_merge`` is a merge that removes a
    source, not its owner.

    ``owes`` is what an owner's delete still has to erase after it.

    That obligation is in the same commit, so a request that dies later is finished by the erasure
    runner. The request retires it when it is done. Merges and clean-up jobs pass nothing.
    """
    from google.cloud import firestore

    from database.go_conversation_purge import UNRESOLVED_SOURCES, arm
    from database.legal_holds import LegalHoldActive
    from database.session_audio_purge_jobs import covered_by_delete, schedule, split_sources

    user = db.collection('users').document(uid)
    conversation_ref = user.collection('conversations').document(conversation_id)
    tombstone_ref = user.collection(COLLECTION).document(conversation_id)
    deferred = _DEFERRED_BATCH_PURGES.get()
    deferred = deferred if deferred is not None and deferred[0] == uid else None
    obligations = ()
    owed_ref = None
    if deferred is not None:
        from database.conversation_batch_purge_jobs import arm_fields, erasure_job_ref, job_ref, post_window_job

        # The tombstone and both obligations share a Commit. The first pass
        # cannot clear the independent delayed discovery pass.
        obligations = (
            (job_ref(db, uid, conversation_id), arm_fields(uid, conversation_id)),
            post_window_job(db, uid, conversation_id),
        )
        if owes is not None:
            owed_ref = erasure_job_ref(db, uid, conversation_id, collection=owes.collection)

    scope = owes.value if owes is not None else None
    erased_sources = frozenset({conversation_id})

    def body(transaction, write_recordings, *, drop_content=False):
        nonlocal erased_sources
        row_snapshot = conversation_ref.get(transaction=transaction)
        row = row_snapshot.to_dict() or {}
        if condition is None and expected_exists and (not row_snapshot.exists or row.get('sync_merged_into')):
            raise ConversationDeleteTargetChanged(conversation_id)
        tombstone = tombstone_ref.get(transaction=transaction)
        owed = owed_ref.get(transaction=transaction) if owed_ref is not None else None
        if owes is not None and owed is not None and review_history_enabled():
            job = owed.to_dict() or {}
            if (
                job.get('review_history_cursor')
                and not marked_as_merge(tombstone.to_dict() or {})
                and not covers_history(tombstone.to_dict(), conversation_id, owes)
            ):
                # A saved page cannot widen the mark that authorized it.
                raise SourcesUndecided(conversation_id)
        if condition is not None:
            _check_delete_condition(condition, row_snapshot, row, tombstone, owed=owed)
        donors = source_list(row.get('sync_merged_from'))
        source_list(row.get(UNRESOLVED_SOURCES))
        erased_sources = frozenset({conversation_id, *(donors or [])})
        unused = owes is not None and _keep_used_recording(
            transaction, db, uid, conversation_id, row_snapshot, tombstone, seen_open
        )
        # A merged source is on the list of the conversation it merged into.
        owes_audio = deferred is not None and not row.get('sync_merged_into')
        covered = covered_by_delete(transaction, db, uid, conversation_id) if owes_audio else []
        merged = bool(row.get('sync_merged_into'))
        sources, unresolved = ([], []) if merged else split_sources(transaction, db, uid, conversation_id, row)
        for reference, fields in obligations:
            snapshot = reference.get(transaction=transaction)
            if not snapshot.exists and not fields.get('post_window'):
                stage_queue_rows(transaction, 'conversation_batch_purge', 'in')
        # The caller's gate keeps a hold out. A caller without one must not cut a held account.
        held = (drop_content or _is_card(row)) and _held(transaction, db, uid)
        if drop_content and held:
            # Whoever asked gets what any erase under a hold gets, and nothing here has changed.
            raise LegalHoldActive('a full conversation cannot be hidden without removing words that a hold keeps')
        seen = []
        recordings = (
            _plan_recordings(db, uid, conversation_id, row, cut=not held, sources=seen) if write_recordings else []
        )
        voices_too = None if source_has_merge_receipt(row) else voice_samples_too
        exclude_history = (
            owes is None or kept_by_merge or _history_excluded(row, tombstone.to_dict() if tombstone.exists else None)
        )
        if not tombstone.exists:
            payload = _tombstone_payload(
                conversation_id,
                row,
                voices_too,
                kept_by_merge=kept_by_merge,
                sources=seen,
                unused_recording=unused,
                scope=scope or NOT_BY_PERSON,
            )
            payload['review_history_excluded'] = exclude_history
            # Only a new request can opt into tracing recordings. Retries have no stable tap identifier.
            if voices_too and expected_exists and not row.get('deleted'):
                payload['voice_sources'] = True
                payload['voice_scope'] = (owes or DeleteScope.CONVERSATION).value
            if condition is not None:
                payload['owner_delete'] = condition.receipt()
            transaction.create(tombstone_ref, payload)
        else:
            flags = {ERASES_VOICE_SAMPLES: voices_too, UNUSED_RECORDING: unused}
            added: dict[str, Any] = {field: True for field, value in flags.items() if value}
            existing = tombstone.to_dict() or {}
            added.update(scope_fields(scope, existing))
            # Cleaning up a claimed source must preserve its owner's pending cascade.
            if (owes is not None or kept_by_merge) and existing.get('review_history_excluded') is not exclude_history:
                added['review_history_excluded'] = exclude_history
            if added:
                transaction.update(tombstone_ref, added)
        if row_snapshot.exists:
            # The erasure that follows reads them there, with the sources that the row lists.
            new = set(unresolved) - set(row.get(UNRESOLVED_SOURCES) or [])
            also = {UNRESOLVED_SOURCES: unresolved} if new else {}
            hide_row(transaction, conversation_ref, row, drop_content=drop_content, also=also)
        # A retried delete preserves the original tombstone and re-arms both passes.
        arm(transaction, db, uid, conversation_id, row, owner_deleted=not kept_by_merge)
        for reference, fields in obligations:
            transaction.set(reference, fields, merge=True)
        if owed is not None and owes is not None:
            _owe_rest(
                transaction,
                owed_ref,
                owed,
                uid,
                conversation_id,
                donors + unresolved,
                owes,
                recording_cut_owed=not write_recordings,
            )
        if owes_audio:
            schedule(transaction, db, uid, sources, conversation_id, covered)
        if unresolved:
            # A repeat adds to the list and never clears it.
            kept = {UNRESOLVED_SOURCES: firestore.ArrayUnion(unresolved)}
            transaction.set(tombstone_ref, kept, merge=True)
        _write_recordings(transaction, db, recordings)

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.USER_DELETE):
        try:
            uncut = _commit_delete(db, body, path='delete')
        except InvalidArgument as error:
            if not _is_full(error):
                raise
            # A row at Firestore's size ceiling has no room for the flag. Its content is erased next anyway.
            uncut = _commit_delete(db, partial(body, drop_content=True), path='delete')
    if deferred is not None and conversation_id not in deferred[1]:
        deferred[1].append(conversation_id)
    # Staged chunks are siblings, including when no conversation was ever created.
    # The tombstone transaction fence prevents a racing upload from restaging them.
    from database.from_segments_chunks import purge_chunks

    purge_chunks(uid, conversation_id, firestore_client=db)
    if uncut is not None:
        raise RecordingCutOwed(conversation_id) from uncut
    if deferred is None:
        # Retrying a committed intent also retries its storage cleanup.
        from database.batch_pipeline_purge import purge_batch_owner

        purge_batch_owner(uid, conversation_id=conversation_id)
    return erased_sources
