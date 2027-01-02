"""Durable listen recording-session bindings and ordered lifecycle envelopes.

The user-scoped resource is the authority for mapping one recording session to
one conversation.  It intentionally stores only routing metadata: never
transcript text, credentials, or WebSocket payloads.  Conversation lifecycle
mutation remains owned by ``utils.conversations.lifecycle``; this adapter only
persists the recording identity and its outbound event sequence.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Mapping, TypedDict

from google.cloud import firestore
from config.capture_retention import RETAINED_AT
from config.server_batch import owned as server_batch_owned
from config import listen_reconnect
from config.batch_pipeline_projection_rebuild import enabled as projection_debt_enabled

from database import recording_facts
from database import (
    conversations as conversations_db,
    mobile_batch_guard,
    mobile_late_marker,
    mobile_late_metrics,
    record_projection_rebuild,
    transcript_pointer,
)
from database.go_conversation_purge import GO_SESSION_BINDING
from database.live_producer import LiveProducer, TOKEN, VERSION
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.quiet_check_retirement import stop_quiet_check_for_conversation
from database._client import get_firestore_client, run_in_transaction
from database.people_stats_cache import invalidate_people_stats_cache

RECORDING_SESSIONS_COLLECTION = 'recording_sessions'
CONVERSATIONS_COLLECTION = 'conversations'
RECORDING_SESSION_SCHEMA_VERSION = 1
LIFECYCLE_ENVELOPE_VERSION = 1
RECORDING_SESSION_LEASE_DURATION = timedelta(minutes=5)
RecordingPhase = Literal['in_progress', 'processing', 'completed', 'failed', 'discarded']

_PHASE_ORDER: dict[str, int] = {
    'in_progress': 0,
    'processing': 1,
    'completed': 2,
    'failed': 2,
    'discarded': 2,
}
_TERMINAL_PHASES = frozenset({'completed', 'failed', 'discarded'})


class RecordingSessionBinding(TypedDict):
    recording_session_id: str
    conversation_id: str
    lifecycle_version: int
    lifecycle_phase: str
    lifecycle_sequence: int
    mapping_conflict: bool


class RecordingSessionEvent(TypedDict):
    recording_session_id: str
    conversation_id: str
    lifecycle_version: int
    lifecycle_phase: str
    lifecycle_sequence: int
    accepted: bool
    discard_reason: str | None


def _made_by(conversation: Mapping[str, Any], recording_session_id: str | None) -> bool:
    external = conversation.get('external_data') or {}
    return bool(recording_session_id) and external.get('recording_session_id') == recording_session_id


def _preserve_registered_audio(conversation: Mapping[str, Any], *, archive_expired: bool = False) -> bool:
    """An empty-row cleanup never authorizes deleting a registered recording.

    Go binds a live row before its first words land, and drops the audio when the bound row is
    missing. A silent upload clears the binding, so the row can be deleted again.
    """
    return bool(
        conversation.get('audio_files')
        or conversation.get(GO_SESSION_BINDING)
        or conversation.get('listen_audio_writers')
        or (not archive_expired and 'listen_audio_revision' in conversation)
        or conversation.get('listen_audio_revisions')
        or conversation.get('mobile_batch_archived')
        or any(str(k).startswith('custody:') for k in conversation.get('record_upload_sessions') or {})
        or mobile_batch_guard.waiting(conversation, _now())
        or (not archive_expired and conversation.get('server_batch_audio_received') is True)
        or conversation.get('server_batch_audio_start') is not None
        or conversation.get('server_batch_audio_end') is not None
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _client(firestore_client: Any = None) -> Any:
    return firestore_client if firestore_client is not None else get_firestore_client()


def _session_ref(client: Any, uid: str, recording_session_id: str) -> Any:
    return (
        client.collection('users')
        .document(uid)
        .collection(RECORDING_SESSIONS_COLLECTION)
        .document(recording_session_id)
    )


def _binding(data: dict[str, Any], recording_session_id: str, *, mapping_conflict: bool) -> RecordingSessionBinding:
    return {
        'recording_session_id': recording_session_id,
        'conversation_id': str(data['conversation_id']),
        'lifecycle_version': int(data.get('lifecycle_version') or LIFECYCLE_ENVELOPE_VERSION),
        'lifecycle_phase': str(data.get('lifecycle_phase') or 'in_progress'),
        'lifecycle_sequence': int(data.get('lifecycle_sequence') or 0),
        'mapping_conflict': mapping_conflict,
    }


def _create_or_get_recording_session_txn(
    transaction: Any,
    session_ref: Any,
    user_ref: Any,
    uid: str,
    recording_session_id: str,
    proposed_conversation_id: str,
    include_conversation_snapshot: bool,
    live_producer: LiveProducer | None = None,
) -> dict[str, Any]:
    now = _now()
    snapshot = session_ref.get(transaction=transaction)
    session_exists = bool(getattr(snapshot, 'exists', False))
    if session_exists:
        current = snapshot.to_dict() or {}
        if current.get('uid') != uid or current.get('recording_session_id') != recording_session_id:
            raise ValueError('recording session identity does not match its document binding')
        binding = _binding(
            current,
            recording_session_id,
            mapping_conflict=current.get('conversation_id') != proposed_conversation_id,
        )
    else:
        current = {
            'schema_version': RECORDING_SESSION_SCHEMA_VERSION,
            'uid': uid,
            'recording_session_id': recording_session_id,
            'conversation_id': proposed_conversation_id,
            'lifecycle_version': LIFECYCLE_ENVELOPE_VERSION,
            'lifecycle_phase': 'in_progress',
            'lifecycle_sequence': 0,
            'created_at': now,
            'updated_at': now,
            'lease_expires_at': now + RECORDING_SESSION_LEASE_DURATION,
        }
        binding = _binding(current, recording_session_id, mapping_conflict=False)

    # Recovery admission discovers the live lease through this marker. Read it
    # before either write, then commit marker + session binding atomically so a
    # sweep can never observe a durable live session whose conversation is
    # still unfenced.
    conversation_ref = user_ref.collection(CONVERSATIONS_COLLECTION).document(binding['conversation_id'])
    conversation_snapshot = conversation_ref.get(transaction=transaction)
    conversation = conversation_snapshot.to_dict() or {} if getattr(conversation_snapshot, 'exists', False) else None
    if conversation is not None and not conversation.get('deleted'):
        # A delete writes its marker before the row says so. A reconnect must not record into that row.
        marker_ref = user_ref.collection(TOMBSTONES).document(binding['conversation_id'])
        if getattr(marker_ref.get(transaction=transaction), 'exists', False):
            conversation['deleted'] = True

    if live_producer is not None:
        if not live_producer.matches(
            uid, proposed_conversation_id, recording_session_id
        ) or not live_producer.can_claim(conversation or {}, current if session_exists else None):
            raise ValueError('live producer fenced')
        current[TOKEN] = live_producer.token
    elif VERSION in (conversation or {}) or TOKEN in current:
        raise ValueError('live producer required')

    if session_exists:
        if (
            current.get('conversation_id') == proposed_conversation_id
            and str(current.get('lifecycle_phase') or 'in_progress') == 'in_progress'
            and not listen_reconnect.producer(conversation or {})
            and not (conversation or {}).get('deleted')
        ):
            renewal: dict[str, Any] = {'lease_expires_at': now + RECORDING_SESSION_LEASE_DURATION, 'updated_at': now}
            if live_producer is not None:
                renewal[TOKEN] = live_producer.token
            transaction.update(session_ref, renewal)
    else:
        transaction.create(session_ref, current)
        if not (conversation or {}).get('deleted'):
            recording_facts.emit_for_owner(
                transaction, user_ref, binding['conversation_id'], 'open', origin_id=recording_session_id
            )

    if conversation is not None and not conversation.get('deleted') and not listen_reconnect.producer(conversation):
        external_data = conversation.get('external_data')
        marker = dict(external_data) if isinstance(external_data, Mapping) else {}
        if marker.get('recording_session_id') != recording_session_id:
            marker['recording_session_id'] = recording_session_id
            transaction.update(conversation_ref, {'external_data': marker})
            conversation['external_data'] = marker
    result: dict[str, Any] = dict(binding)
    if include_conversation_snapshot:
        result['conversation_snapshot'] = conversation
        result['conversation_snapshot_known'] = True
    return result


def create_or_get_recording_session(
    uid: str,
    recording_session_id: str,
    proposed_conversation_id: str,
    *,
    firestore_client: Any = None,
    include_conversation_snapshot: bool = False,
    live_producer: LiveProducer | None = None,
) -> dict[str, Any]:
    """Atomically bind a session to exactly one canonical conversation ID."""
    if not uid or not recording_session_id or not proposed_conversation_id:
        raise ValueError('uid, recording_session_id, and proposed_conversation_id are required')
    client = _client(firestore_client)
    return run_in_transaction(
        client,
        _create_or_get_recording_session_txn,
        _session_ref(client, uid, recording_session_id),
        client.collection('users').document(uid),
        uid,
        recording_session_id,
        proposed_conversation_id,
        include_conversation_snapshot,
        live_producer,
    )


def _renew_recording_session_lease_txn(
    transaction: Any,
    session_ref: Any,
    uid: str,
    recording_session_id: str,
    conversation_id: str,
    live_producer: LiveProducer | None = None,
) -> bool:
    snapshot = session_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    current = snapshot.to_dict() or {}
    if (
        current.get('uid') != uid
        or current.get('recording_session_id') != recording_session_id
        or current.get('conversation_id') != conversation_id
        or str(current.get('lifecycle_phase') or 'in_progress') != 'in_progress'
        or current.get('listen_producer_token')
    ):
        return False
    if live_producer is None:
        if TOKEN in current:
            return False
    elif not live_producer.bound(current) or current.get(TOKEN) != live_producer.token:
        return False
    now = _now()
    transaction.update(
        session_ref,
        {'lease_expires_at': now + RECORDING_SESSION_LEASE_DURATION, 'updated_at': now},
    )
    return True


def renew_recording_session_lease(
    uid: str,
    recording_session_id: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
    live_producer: LiveProducer | None = None,
) -> bool:
    """Renew a live session's lease against its identity and phase fence."""
    if not uid or not recording_session_id or not conversation_id:
        return False
    client = _client(firestore_client)
    return run_in_transaction(
        client,
        _renew_recording_session_lease_txn,
        _session_ref(client, uid, recording_session_id),
        uid,
        recording_session_id,
        conversation_id,
        live_producer,
    )


def get_recording_session(
    uid: str,
    recording_session_id: str,
    *,
    firestore_client: Any = None,
) -> RecordingSessionBinding | None:
    """Read the canonical binding without proposing or mutating an identity."""
    if not uid or not recording_session_id:
        raise ValueError('uid and recording_session_id are required')
    snapshot = _session_ref(_client(firestore_client), uid, recording_session_id).get()
    if not getattr(snapshot, 'exists', False):
        return None
    data = snapshot.to_dict() or {}
    if data.get('uid') != uid or data.get('recording_session_id') != recording_session_id:
        raise ValueError('recording session identity does not match its document binding')
    return _binding(data, recording_session_id, mapping_conflict=False)


def tombstone_and_delete_empty_conversation(
    uid: str,
    conversation_id: str,
    recording_session_id: str | None,
    *,
    firestore_client: Any = None,
    deleted_conversation: dict[str, Any] | None = None,
    recovery_cutoff: datetime | None = None,
    require_expired_recording_lease: bool = False,
    allow_empty_server_batch: bool = False,
    transaction_guard: Any = None,
    creator_only: bool = False,
) -> bool:
    """Atomically delete an empty live row and terminalize its bound session.

    ``creator_only`` keeps a row that no longer names ``recording_session_id``: another socket
    stamps its own session when it takes a recording over.

    Segment/photo writes set the conversation's durable ``has_content`` marker
    in transactions on this same parent document. Firestore therefore retries
    this transaction when a late content write wins, preventing cleanup from
    deleting user data based on a stale empty read.

    ``deleted_conversation``, when supplied, receives the raw snapshot this
    transaction actually deleted. Physical cleanup that has to reason about the
    row's contents must read them from here rather than fetching the document
    itself: by the time this returns the row is gone, and a fetch beforehand
    would decide against a snapshot a concurrent write can still invalidate.
    """
    client = _client(firestore_client)
    conversation_ref = (
        client.collection('users').document(uid).collection(CONVERSATIONS_COLLECTION).document(conversation_id)
    )
    session_ref = _session_ref(client, uid, recording_session_id) if recording_session_id else None

    marker = record_projection_rebuild.marker_ref(client, uid, conversation_id) if projection_debt_enabled() else None
    # Keep the original version across transaction retries. A later producer
    # restamp belongs to the repair consumer, even if cleanup still removes the row.
    observed_marker = marker.get() if marker is not None else None
    marker_version = observed_marker.update_time if observed_marker is not None and observed_marker.exists else None

    marked_empty = False

    @firestore.transactional
    def _delete_empty(transaction: Any) -> bool:
        nonlocal marked_empty
        marked_empty = False
        # The guard authorizes the owner before even reading the row. It may
        # enroll its own row/job reads in the same transaction conflict set.
        if transaction_guard is not None:
            transaction_guard(transaction, None)
        snapshot = conversation_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return False
        conversation = snapshot.to_dict() or {}
        if RETAINED_AT in conversation or (creator_only and not _made_by(conversation, recording_session_id)):
            return False
        closed_empty_batch = bool(
            server_batch_owned(conversation)
            and (
                (allow_empty_server_batch and conversation.get('server_batch_audio_closed') is True)
                or (require_expired_recording_lease and conversation.get('server_batch_audio_received') is False)
            )
            and conversation.get('server_batch_audio_received') is False
            and conversation.get('server_batch_audio_start') is None
            and conversation.get('server_batch_audio_end') is None
        )
        if (
            conversation.get('status') not in ({'in_progress', 'processing'} if closed_empty_batch else {'in_progress'})
            or conversation.get('discarded')
            or conversation.get('deleted')
            or conversation.get('is_locked')
            or conversation.get('sync_content_revision')
            or (server_batch_owned(conversation) and not closed_empty_batch)
            or _preserve_registered_audio(conversation)
            or conversations_db.raw_conversation_has_content(uid, conversation)
        ):
            return False

        if require_expired_recording_lease:
            from database import conversation_finalization_jobs as jobs_db
            from utils.conversations.lifecycle_clocks import speech_clock

            now = _now()
            speech = speech_clock(uid, conversation)
            expiry = jobs_db.recording_session_lease_expiry(
                transaction,
                conversation_ref.parent.parent.collection(RECORDING_SESSIONS_COLLECTION),
                uid,
                conversation_id,
                conversation,
                now,
            )
            if (
                recovery_cutoff is None
                or speech is None
                or speech > recovery_cutoff
                or expiry is None
                or expiry > now
                or (conversation.get('external_data') or {}).get('recording_session_id') != recording_session_id
            ):
                return False

        if marker is not None and marker_version is not None:
            current_marker = marker.get(transaction=transaction)
            delete_marker = current_marker.exists and current_marker.update_time == marker_version
        else:
            delete_marker = False

        if session_ref is not None:
            session_snapshot = session_ref.get(transaction=transaction)
            if getattr(session_snapshot, 'exists', False):
                session = session_snapshot.to_dict() or {}
                if (
                    session.get('uid') == uid
                    and session.get('recording_session_id') == recording_session_id
                    and session.get('conversation_id') == conversation_id
                ):
                    if mobile_batch_guard.pending(session):
                        return False
                    phase = str(session.get('lifecycle_phase') or 'in_progress')
                    if phase not in _TERMINAL_PHASES:
                        updated_at = _now()
                        late = {}
                        # Only the quiet worker supplies both proofs without the orphan-repair override.
                        if (
                            require_expired_recording_lease
                            and transaction_guard is not None
                            and closed_empty_batch
                            and not allow_empty_server_batch
                        ):
                            late = mobile_late_marker.empty_patch(
                                client,
                                transaction,
                                conversation_ref,
                                conversation,
                                recording_session_id,
                                session,
                                updated_at,
                            )
                            marked_empty = bool(late)
                        transaction.update(
                            session_ref,
                            {
                                **late,
                                'lifecycle_phase': 'discarded',
                                'lifecycle_sequence': int(session.get('lifecycle_sequence') or 0) + 1,
                                'updated_at': updated_at,
                                'empty_row_removed_at': updated_at,
                            },
                        )
        if deleted_conversation is not None:
            # A contended transaction re-runs this function, so publish the
            # snapshot that belongs to the attempt that actually commits.
            deleted_conversation.clear()
            deleted_conversation.update(conversation)
        if delete_marker:
            transaction.delete(marker)
        transaction.delete(conversation_ref)
        return True

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.EMPTY_DELETE):
        deleted = transcript_pointer.run_preloaded_transactional(client, _delete_empty)
    if deleted:
        if marked_empty:
            mobile_late_metrics.observe('empty_marked')
        stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=client)
        invalidate_people_stats_cache(uid)
    return deleted


def delete_expired_shell(client, transaction, ref, uid, cid, row, now):
    """Only the archive expiry transaction can discount the first buffered frame."""
    structured = row.get('structured') or {}
    if not isinstance(structured, dict) or any(
        structured.get(k) for k in ('title', 'overview', 'sections', 'events', 'action_items', 'gist')
    ):
        return False
    if _preserve_registered_audio(row, archive_expired=True) or any(
        row.get(key)
        for key in (
            'sync_content_revision',
            'record_audio_partial',
            'record_projection_revision',
            'record_upload_sessions',
            'record_upload_failed',
            'record_wal_handoff_present',
            'record_upload_revision',
        )
    ):
        return False
    sid = (row.get('external_data') or {}).get('recording_session_id')
    if sid:
        session_ref = _session_ref(client, uid, sid)
        session = session_ref.get(transaction=transaction).to_dict() or {}
        if session.get('conversation_id') == cid and session.get('uid') == uid:
            if mobile_batch_guard.pending(session):
                return False
            if session.get('lifecycle_phase') not in _TERMINAL_PHASES:
                transaction.update(
                    session_ref,
                    {
                        **_phase_update('discarded', int(session.get('lifecycle_sequence') or 0), now),
                        'empty_row_removed_at': now,
                    },
                )
    transaction.delete(ref)
    return True


def _phase_update(phase: RecordingPhase, sequence: int, now: datetime) -> dict[str, Any]:
    return {'lifecycle_phase': phase, 'lifecycle_sequence': sequence + 1, 'updated_at': now}


def prepare_recovered_completion(
    client: Any, transaction: Any, uid: str, cid: str, sid: str, token: str, now: datetime
) -> tuple[Any, dict[str, Any]] | None:
    """Prepare a terminal envelope for a drained producer. The projection transaction owns its write."""
    ref = _session_ref(client, uid, sid)
    session = ref.get(transaction=transaction).to_dict() or {}
    sequence = session.get('lifecycle_sequence')
    expiry = session.get('lease_expires_at')
    if (
        session.get('uid') != uid
        or session.get('recording_session_id') != sid
        or session.get('conversation_id') != cid
        or session.get('mapping_conflict')
        or TOKEN in session
        or session.get('listen_producer_token') != token
        or session.get('schema_version') != RECORDING_SESSION_SCHEMA_VERSION
        or session.get('lifecycle_version') != LIFECYCLE_ENVELOPE_VERSION
        or session.get('lifecycle_phase') not in ('in_progress', 'processing')
        or type(sequence) is not int
        or not 0 <= sequence < 2**63 - 1
        or not isinstance(expiry, datetime)
        or expiry.tzinfo is None
        or expiry > now
    ):
        return None
    return ref, _phase_update('completed', sequence, now)


def _record_lifecycle_event_txn(
    transaction: Any,
    session_ref: Any,
    recording_session_id: str,
    conversation_id: str,
    phase: RecordingPhase,
) -> RecordingSessionEvent:
    snapshot = session_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': conversation_id,
            'lifecycle_version': LIFECYCLE_ENVELOPE_VERSION,
            'lifecycle_phase': phase,
            'lifecycle_sequence': 0,
            'accepted': False,
            'discard_reason': 'missing_session',
        }
    current = snapshot.to_dict() or {}
    bound_conversation_id = str(current.get('conversation_id') or '')
    version = int(current.get('lifecycle_version') or LIFECYCLE_ENVELOPE_VERSION)
    sequence = int(current.get('lifecycle_sequence') or 0)
    current_phase = str(current.get('lifecycle_phase') or 'in_progress')
    if bound_conversation_id != conversation_id:
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': bound_conversation_id,
            'lifecycle_version': version,
            'lifecycle_phase': current_phase,
            'lifecycle_sequence': sequence,
            'accepted': False,
            'discard_reason': 'mapping_conflict',
        }
    if current_phase in _TERMINAL_PHASES and phase != current_phase:
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': bound_conversation_id,
            'lifecycle_version': version,
            'lifecycle_phase': current_phase,
            'lifecycle_sequence': sequence,
            'accepted': False,
            'discard_reason': 'terminal_immutable',
        }
    if _PHASE_ORDER[phase] < _PHASE_ORDER.get(current_phase, -1):
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': bound_conversation_id,
            'lifecycle_version': version,
            'lifecycle_phase': current_phase,
            'lifecycle_sequence': sequence,
            'accepted': False,
            'discard_reason': 'stale_event',
        }
    if phase == current_phase:
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': bound_conversation_id,
            'lifecycle_version': version,
            'lifecycle_phase': current_phase,
            'lifecycle_sequence': sequence,
            'accepted': True,
            'discard_reason': None,
        }

    update = _phase_update(phase, sequence, _now())
    transaction.update(session_ref, update)
    return {
        'recording_session_id': recording_session_id,
        'conversation_id': bound_conversation_id,
        'lifecycle_version': version,
        'lifecycle_phase': phase,
        'lifecycle_sequence': update['lifecycle_sequence'],
        'accepted': True,
        'discard_reason': None,
    }


def record_lifecycle_event(
    uid: str,
    recording_session_id: str,
    conversation_id: str,
    phase: RecordingPhase,
    *,
    firestore_client: Any = None,
) -> RecordingSessionEvent:
    """Append a monotonic lifecycle envelope, rejecting stale or misbound events."""
    if phase not in _PHASE_ORDER:
        raise ValueError(f'unsupported recording lifecycle phase: {phase}')
    client = _client(firestore_client)
    return run_in_transaction(
        client,
        _record_lifecycle_event_txn,
        _session_ref(client, uid, recording_session_id),
        recording_session_id,
        conversation_id,
        phase,
    )
