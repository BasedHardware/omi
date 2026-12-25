"""Content-free user deletion intent, independent of hard-delete/processing rollback."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from enum import Enum
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from typing import Any, Iterator, List, Optional, Tuple
from uuid import uuid4

from google.api_core.exceptions import AlreadyExists, NotFound

from config.parked_conversations import parked_terminal_status_enabled
from database._client import db
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.fsr_read_cache import cache_writer
from database import privacy_check_metrics as metrics
from database import live_privacy_lease
from database.privacy_negative_cache import decide

COLLECTION = 'deleted_conversations'


class ConversationDeleteTargetChanged(RuntimeError):
    """The conversation disappeared after the delete request observed it."""


_DEFERRED_BATCH_PURGES: ContextVar[Optional[Tuple[str, List[str]]]] = ContextVar(
    'deferred_conversation_batch_purges', default=None
)


def is_deleted(uid: str, conversation_id: str) -> bool:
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
    return marker


def _tombstone_payload(conversation_id: str, row: dict) -> dict:
    # Store identity only, never transcript, structured data, or calendar identity.
    external = row.get('external_data') or {}
    return {
        **deletion_metadata(conversation_id, row, datetime.now(timezone.utc)),
        'client_session_id': external.get('from_segments_client_session_id'),
    }


@cache_writer('tombstone_negative_cache')
def accept_deletion(
    uid: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
    legal_hold_deferred: bool = False,
    arm_erasure: bool = True,
    expected_exists: bool = False,
) -> None:
    """Accept a delete without the account gate: hide it now, owe its erasure durably.

    One transaction writes the tombstone (kept if a retry already wrote it), marks
    the row ``deleted`` so every product read drops it at once, and arms the
    erasure obligation; its runner performs the request's cascade under the gate,
    which also arms the batch purge. Nothing is erased here. An active legal hold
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
    """
    from database._client import get_firestore_client
    from database.conversation_batch_purge_jobs import accept_fields, erasure_job_ref
    from database.go_conversation_purge import GO_SESSION_BINDING, arm
    from database.legal_holds import assert_account_deletion_permitted

    if not legal_hold_deferred:
        assert_account_deletion_permitted(uid)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    conversation_ref = user.collection('conversations').document(conversation_id)
    tombstone_ref = user.collection(COLLECTION).document(conversation_id)
    obligation_ref = erasure_job_ref(client, uid, conversation_id)

    def body(transaction):
        row_snapshot = conversation_ref.get(
            field_paths=[
                'external_data',
                'created_at',
                'started_at',
                'deleted',
                'sync_merged_from',
                'sync_merged_into',
                'status',
                GO_SESSION_BINDING,
            ],
            transaction=transaction,
        )
        # If undo removed or a concurrent merge absorbed a row this request already
        # observed, refuse to tombstone or erase a redirect donor.
        if expected_exists and (not row_snapshot.exists or (row_snapshot.to_dict() or {}).get('sync_merged_into')):
            raise ConversationDeleteTargetChanged(conversation_id)
        tombstone = tombstone_ref.get(transaction=transaction)
        tombstone_exists = tombstone.exists
        owed = obligation_ref.get(transaction=transaction) if arm_erasure else None
        # A held non-cascade delete arms nothing, but an obligation an earlier accept armed still erases it.
        prior_owed = (
            obligation_ref.get(transaction=transaction).exists if legal_hold_deferred and not arm_erasure else False
        )
        row = (row_snapshot.to_dict() or {}) if row_snapshot.exists else {}
        # Merge donors are read now, while the row exists: their canonical audio is erased with it.
        # A retry after the row is gone keeps the donors an earlier acceptance recorded.
        sources = list((owed.to_dict() or {}).get('audio_source_ids') or []) if owed is not None and owed.exists else []
        for source in row.get('sync_merged_from') or []:
            if source and source != conversation_id and str(source) not in sources:
                sources.append(str(source))
        if not tombstone_exists:
            payload = _tombstone_payload(conversation_id, row)
            if legal_hold_deferred:
                payload['legal_hold_deferred'] = True
                payload['erasure_armed'] = arm_erasure or prior_owed
            transaction.create(tombstone_ref, payload)
        elif legal_hold_deferred:
            # A held retry (or a cascade after a held non-cascade delete) must stay
            # visible to release follow-up, and armed erasure is never un-armed.
            existing = tombstone.to_dict() or {}
            armed = existing.get('erasure_armed') is True or arm_erasure or prior_owed
            if existing.get('legal_hold_deferred') is not True or existing.get('erasure_armed') is not armed:
                transaction.update(tombstone_ref, {'legal_hold_deferred': True, 'erasure_armed': armed})
        if row_snapshot.exists:
            updates: dict[str, str | bool] = {} if row.get('deleted') else {'deleted': True}
            if row.get('status') == 'processing' and parked_terminal_status_enabled():
                updates['status'] = 'completed'
            if updates:
                transaction.update(conversation_ref, updates)
        if owed is None:
            return
        arm(transaction, client, uid, conversation_id, row)
        owed_fields = accept_fields(uid, conversation_id, audio_source_ids=sources)
        if owed.exists:
            # The acceptance owes a full cascade. An earlier response-time audio purge cannot settle it.
            owed_fields['audio_purge_revision'] = None
            transaction.update(obligation_ref, owed_fields)  # generation/attempts/lease survive a re-accept
        else:
            transaction.set(obligation_ref, owed_fields)
            stage_queue_rows(transaction, 'conversation_erasure', 'in')

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.USER_DELETE):
        _in_transaction(client, body)


def clear_legal_hold_deferral(uid: str, conversation_id: str, *, firestore_client: Any = None) -> None:
    """The held accept fell through to a normal delete: release follow-up no longer owes it."""
    from database._client import get_firestore_client

    client = firestore_client if firestore_client is not None else get_firestore_client()
    tombstone_ref = client.collection('users').document(uid).collection(COLLECTION).document(conversation_id)
    try:
        tombstone_ref.update({'legal_hold_deferred': False})
    except NotFound:
        pass  # Gone already (an account wipe or another delete): nothing left to reconcile.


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
        prior_sources = [str(source) for source in owed.get('audio_source_ids') or []]
        sources = list(dict.fromkeys(prior_sources + source_ids))
        transaction.update(tombstone_ref, {'legal_hold_deferred': True, 'erasure_armed': True})
        fields = accept_fields(uid, conversation_id, audio_source_ids=sources)
        fields['audio_purge_revision'] = None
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
        prior_sources = [str(source) for source in owed.get('audio_source_ids') or []]
        fields = accept_fields(uid, conversation_id, audio_source_ids=list(dict.fromkeys(prior_sources + source_ids)))
        can_settle = not owed or owed.get('audio_purge_revision') is not None
        if can_settle:
            fields['audio_purge_revision'] = revision
        if owed.get('due_at') is None:
            fields['due_at'] += timedelta(seconds=due_in_seconds)
        else:
            del fields['due_at']  # an earlier arm keeps its schedule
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
        if not {str(source) for source in owed.get('audio_source_ids') or []} <= set(source_ids):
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


def _owe_rest(
    transaction: Any, ref: Any, owed: Any, uid: str, conversation_id: str, row: dict, scope: DeleteScope
) -> None:
    from database.conversation_batch_purge_jobs import INTERRUPTED_DELETE_SECONDS, accept_fields

    prior = (owed.to_dict() or {}) if owed.exists else {}
    known = [str(source) for source in prior.get('audio_source_ids') or []]
    donors = [str(source) for source in row.get('sync_merged_from') or [] if source and source != conversation_id]
    sources = list(dict.fromkeys(known + donors))
    fields: dict[str, Any] = {}
    if not owed.exists:
        fields = accept_fields(uid, conversation_id, audio_source_ids=sources)
        fields['due_at'] += timedelta(seconds=INTERRUPTED_DELETE_SECONDS)
        if scope is DeleteScope.EVERYTHING:
            # The purge owed before the 204 takes this arm over and retires it (``owe_audio_purge``).
            fields['audio_purge_revision'] = uuid4().hex
        stage_queue_rows(transaction, 'conversation_erasure', 'in')
    elif sources != known:
        fields['audio_source_ids'] = sources
    if scope is DeleteScope.WITH_MEMORIES and prior.get('retract_memories') is not True:
        fields['retract_memories'] = True
    if fields:
        transaction.set(ref, fields, merge=True)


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

    return run(client.transaction())


@cache_writer('tombstone_negative_cache')
def record_deletion(
    uid: str, conversation_id: str, *, expected_exists: bool = False, owes: DeleteScope | None = None
) -> None:
    """Commit the deletion record. ``owes`` is what an owner's delete still has to erase after it.

    That obligation is in the same commit, so a request that dies later is finished by the erasure
    runner. The request retires it when it is done. Merges and clean-up jobs pass nothing.
    """
    from database.go_conversation_purge import GO_SESSION_BINDING, arm
    from database.session_audio_purge_jobs import covered_by_delete, schedule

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

    if expected_exists or deferred is not None:

        def body(transaction):
            row_snapshot = conversation_ref.get(transaction=transaction)
            row = row_snapshot.to_dict() or {}
            if expected_exists and (not row_snapshot.exists or row.get('sync_merged_into')):
                raise ConversationDeleteTargetChanged(conversation_id)
            tombstone = tombstone_ref.get(transaction=transaction)
            # A merged source is on the list of the conversation it merged into.
            owes_audio = deferred is not None and not row.get('sync_merged_into')
            covered = covered_by_delete(transaction, db, uid, conversation_id) if owes_audio else []
            owed = owed_ref.get(transaction=transaction) if owed_ref is not None else None
            for reference, fields in obligations:
                snapshot = reference.get(transaction=transaction)
                if not snapshot.exists and not fields.get('post_window'):
                    stage_queue_rows(transaction, 'conversation_batch_purge', 'in')
            if not tombstone.exists:
                transaction.create(tombstone_ref, _tombstone_payload(conversation_id, row))
            # A retried delete preserves the original tombstone and re-arms both passes.
            arm(transaction, db, uid, conversation_id, row)
            for reference, fields in obligations:
                transaction.set(reference, fields, merge=True)
            if owed is not None and owes is not None:
                _owe_rest(transaction, owed_ref, owed, uid, conversation_id, row, owes)
            if owes_audio:
                schedule(transaction, db, uid, row.get('sync_merged_from') or [], conversation_id, covered)
            return row

        row = _in_transaction(db, body)
    else:
        row = conversation_ref.get().to_dict() or {}
        tombstone_payload = _tombstone_payload(conversation_id, row)
        if row.get(GO_SESSION_BINDING):
            try:
                batch = db.batch()
                batch.create(tombstone_ref, tombstone_payload)
                arm(batch, db, uid, conversation_id, row)
                batch.commit()
            except AlreadyExists:
                # A retried delete preserves the original tombstone.
                batch = db.batch()
                arm(batch, db, uid, conversation_id, row)
                batch.commit()
        else:
            try:
                tombstone_ref.create(tombstone_payload)
            except AlreadyExists:
                # Preserve the binding on retries after hard cleanup.
                pass
    if deferred is not None and conversation_id not in deferred[1]:
        deferred[1].append(conversation_id)
    # Staged chunks are siblings, including when no conversation was ever created.
    # The tombstone transaction fence prevents a racing upload from restaging them.
    from database.from_segments_chunks import purge_chunks

    purge_chunks(uid, conversation_id, firestore_client=db)
    if row.get('v3_derived') or row.get('recording_pieces'):
        from database.conversations_v3 import release_claims

        release_claims(uid, {**row, 'id': conversation_id}, firestore_client=db)
    if deferred is not None:
        return
    # Intent remains durable if storage cleanup fails, and retry runs the purge
    # again even when the original tombstone already exists.
    from database.batch_pipeline_purge import purge_batch_owner

    purge_batch_owner(uid, conversation_id=conversation_id)
