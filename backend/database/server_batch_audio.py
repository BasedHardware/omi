"""Committed original-audio content and bounds for server batch capture."""

import logging
import math
from datetime import datetime, timezone
from typing import Any, Literal

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config import listen_reconnect
from config.recorded_time_tolerances import CONTINUE_GAP_SECONDS
from config.server_batch import (
    MARKER,
    PREVIEW_CUSTODY_MARKER,
    has_retained_audio,
    language_compatible,
    no_live_audio_evidence,
    producer_drained,
    owned as server_batch_owned,
)
from config.record_seal_owner import go_unsealed
from database import recording_facts
from database._client import get_firestore_client, run_transactional, is_retryable_firestore_transaction_error
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.go_conversation_purge import GO_SESSION_BINDING
from database.home_feed_writer import note_stored_conversation
from utils.observability.finalization import finalization_diagnostic_id

_NEIGHBOUR_LIMIT = 50
_NEIGHBOUR_FIELDS = (
    'source',
    'client_device_id',
    'v3_derived',
    'started_at',
    'finished_at',
    'server_batch_audio_start',
    'server_batch_audio_end',
    'server_batch_audio_received',
    'status',
)


def _bound_job(client, transaction, row, uid, conversation_id):
    job_id = row.get('finalization_job_id')
    if not isinstance(job_id, str) or not job_id or '/' in job_id:
        return {}
    job = client.collection(FINALIZATION_JOBS_COLLECTION).document(job_id).get(transaction=transaction).to_dict() or {}
    if (
        job.get('uid') != uid
        or job.get('conversation_id') != conversation_id
        or not row.get('finalization_revision')
        or job.get('finalization_revision') != row['finalization_revision']
    ):
        return {}
    return job


def _open_to_other_socket(client, transaction, row, uid, conversation_id) -> bool:
    """May a socket that does not own the recording still add audio it has already stored?

    A phone's previous connection, or its native background socket, can finish storing a window after a
    newer connection took the recording over. That is this recording's sound, so an open recording keeps
    it. Nothing here reopens a closed one, and a deletion is read in the caller's transaction.
    """
    closed = ('server_batch_audio_closed', 'finalization_job_id', 'deferred')
    if row.get('status') != 'in_progress' or any(row.get(key) for key in closed):
        return False
    try:
        assert_batch_write_allowed(client, transaction, uid, conversation_ids=(conversation_id,), live=True)
    except BatchPrivacyBlocked:
        return False
    return True


# Plain reads, not transactional ones: they only decide where a clock may stand, and must not lock live rows.
def _rows_ending_after(client, uid, moment) -> list[tuple[str, dict[str, Any]]]:
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('finished_at', '>', datetime.fromtimestamp(moment, timezone.utc)))
        .order_by('finished_at')
        .select(_NEIGHBOUR_FIELDS)
        .limit(_NEIGHBOUR_LIMIT)
    )
    return [(snapshot.id, snapshot.to_dict() or {}) for snapshot in query.stream(timeout=3, retry=FIRESTORE_NO_RETRY)]


def _deletion_starts_between(client, uid, start, end) -> bool:
    """An erased conversation leaves only its marker, and the marker only its start."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('deleted_conversations')
        .where(filter=FieldFilter('started_at', '>=', datetime.fromtimestamp(start, timezone.utc)))
        .where(filter=FieldFilter('started_at', '<', datetime.fromtimestamp(end, timezone.utc)))
        .limit(1)
    )
    return any(True for _ in query.stream(timeout=3, retry=FIRESTORE_NO_RETRY))


def _maybe_same_device(row, other) -> bool:
    ids = {row.get('client_device_id') or None, other.get('client_device_id') or None}
    return other.get('source') == row.get('source') and (len(ids) == 1 or None in ids)


def _stretch_is_free(client, uid, conversation_id, row, start, end) -> bool:
    """No other recording of this device, and nothing the person deleted, lies between two clocks."""
    # A recording that is still going can be a pause and a window past the last end it stored.
    neighbours = _rows_ending_after(client, uid, start - 2 * CONTINUE_GAP_SECONDS)
    if len(neighbours) >= _NEIGHBOUR_LIMIT:
        return False
    try:
        taken = [(span['start'].timestamp(), span['end'].timestamp()) for span in row.get('deleted_spans') or ()]
        for other_id, other in neighbours:
            # A card repeats its recordings' time. Another device may record the same minutes.
            if other_id == conversation_id or other.get('v3_derived') or not _maybe_same_device(row, other):
                continue
            going = {'in_progress'}
            if has_retained_audio(other):
                left, right = other['server_batch_audio_start'], other['server_batch_audio_end']
            else:
                left, right = other['started_at'].timestamp(), other['finished_at'].timestamp()
                going.add('processing')  # Finished before its first window was stored.
            if other.get('status') in going and other.get('server_batch_audio_received') is True:
                right = math.inf
            taken.append((left, right))
    except (AttributeError, KeyError, TypeError):
        return False
    if any(left < right and left < end and right > start for left, right in taken):
        return False
    return not _deletion_starts_between(client, uid, start, end)


def _other_socket_bounds(client, uid, conversation_id, row, start, end) -> tuple[float, float]:
    """Where another socket's window may put the clocks of a recording that already has audio.

    The sound is in the recording's files at its own time wherever the clocks stand. A clock stays when the
    pause next to the window is one that ends a recording, or when the stretch it would cross is taken.
    """
    first, last = row['server_batch_audio_start'], row['server_batch_audio_end']
    left, right = min(start, first), max(end, last)
    if left < first and not (
        first - end <= CONTINUE_GAP_SECONDS and _stretch_is_free(client, uid, conversation_id, row, left, first)
    ):
        left = first
    if right > last and not (
        start - last <= CONTINUE_GAP_SECONDS and _stretch_is_free(client, uid, conversation_id, row, last, right)
    ):
        right = last
    return left, right


def close_missing_window(
    uid, conversation_id, job_id, generation, epoch, *, go_session_id=None, drained=False, firestore_client=None
):
    """Serialize the notes fallback against the first stamp. A winning stamp needs a fresh admission."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def close(transaction):
        row = ref.get(transaction=transaction).to_dict() or {}
        if (
            row.get('finalization_job_id') != job_id
            or not server_batch_owned(row)
            or has_retained_audio(row)
            or any(row.get(k) for k in ('deleted', 'discarded', 'is_locked', 'uses_custom_stt'))
            or not row.get('private_cloud_sync_enabled')
        ):
            return False
        if go_session_id is not None:
            # An upload, first frame or normal close that beat us needs fresh admission.
            producer = listen_reconnect.producer(row)
            lease = listen_reconnect.utc(producer.get('lease_expires_at'))
            if (
                row.get(GO_SESSION_BINDING) != go_session_id
                or not no_live_audio_evidence(row)
                or not row.get('transcript_segments')
                or (producer and row.get('record_audio_closed') is True)
                or (producer.get('phase') == 'active' and lease and lease > datetime.now(timezone.utc))
            ):
                return False
        elif row.get('server_batch_audio_received') is not True:
            return False
        job = _bound_job(client, transaction, row, uid, conversation_id)
        if (
            job.get('status') != 'leased'
            or job.get('dispatch_generation') != generation
            or job.get('lease_epoch') != epoch
            or (drained and not producer_drained(row))
            or (not drained and not job.get('live_archive_wait_started_at'))
        ):
            return False
        if not row.get('server_batch_audio_closed'):
            transaction.update(ref, {'server_batch_audio_closed': True})
            # Closing the archive window proves neither silence nor zero bytes.
            if not go_unsealed(row):
                recording_facts.emit(transaction, ref, 'words_saved' if row.get('transcript_segments') else 'sealed')
        return True

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.SERVER_BATCH_AUDIO_CLOSE):
        return run_transactional(client, close)


def note_server_batch_audio(
    uid: str,
    conversation_id: str,
    start: float,
    end: float,
    *,
    firestore_client=None,
    producer_token: str | None = None,
) -> bool | Literal['finalized']:
    """Retain audio-only content after a committed original-audio window.

    Window/reconnect bounds merge monotonically in the same transaction that
    fences empty cleanup. Only the owning producer can distinguish a bound
    finalization from a refusal, using that same transaction snapshot. Another
    socket's stored window is accepted while the recording is open, so the phone
    is told it is kept, and moves the bounds only by ``_other_socket_bounds``.
    """
    if not (math.isfinite(start) and math.isfinite(end) and start < end):
        raise ValueError('desktop batch requires a nonempty finite capture span')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def note(transaction):
        snapshot = ref.get(transaction=transaction)
        row = snapshot.to_dict() or {}
        note_stored_conversation(transaction, ref, row)
        if not snapshot.exists or (row.get('server_batch_audio_closed') and not has_retained_audio(row)):
            logging.getLogger(__name__).warning(
                'event=live_archive_late_commit outcome=%s recording_hash=%s',
                'closed' if snapshot.exists else 'missing',
                finalization_diagnostic_id(conversation_id),
            )
        if (
            not snapshot.exists
            or not server_batch_owned(row)
            or not row.get('private_cloud_sync_enabled')
            or row.get('uses_custom_stt')
            or row.get('data_protection_level', 'enhanced') not in {'standard', 'enhanced'}
            or any(row.get(key) for key in ('deleted', 'discarded', 'is_locked'))
        ):
            return False
        late = row.get('status') in {'processing', 'completed'}
        other_socket = not listen_reconnect.write_owned(row, producer_token)
        if other_socket:
            if not _open_to_other_socket(client, transaction, row, uid, conversation_id):
                return False
        elif producer_token:
            if not listen_reconnect.producer(row):
                return False
            job_id = row.get('finalization_job_id')
            if (
                row.get('status') in {'processing', 'completed'}
                and isinstance(job_id, str)
                and job_id
                and has_retained_audio(row)
            ):
                # The job owns the sealed window. Never move its bounds or reopen the row.
                return 'finalized'
            if row.get('server_batch_audio_closed'):
                return False
            if row.get('status') != 'in_progress':
                if (
                    not late
                    or row.get('server_batch_audio_received') is not True
                    or 'server_batch_audio_start' in row
                    or 'server_batch_audio_end' in row
                    or _bound_job(client, transaction, row, uid, conversation_id).get('status')
                    not in {'queued', 'leased'}
                ):
                    return False
        elif late and row.get('server_batch_audio_closed') and not has_retained_audio(row):
            return False
        first = min(start, row.get('server_batch_audio_start', start))
        last = max(end, row.get('server_batch_audio_end', end))
        if other_socket and has_retained_audio(row):
            first, last = _other_socket_bounds(client, uid, conversation_id, row, start, end)
            if (first, last) == (row['server_batch_audio_start'], row['server_batch_audio_end']):
                return True
        started_at, finished_at = datetime.fromtimestamp(first, timezone.utc), datetime.fromtimestamp(
            last, timezone.utc
        )
        patch: dict[str, Any] = {
            'server_batch_audio_start': first,
            'server_batch_audio_end': last,
            'has_content': True,
            'server_batch_audio_received': True,
        }
        # A late piece may cover only the beginning of a longer Go recording.
        if not (late and producer_token):
            patch.update(started_at=started_at, finished_at=finished_at)
        # A Python producer can resume a Go-created frame clock after rollback.
        # Extend only the exact committed span, never a speech or device clock.
        if (
            (producer_token or other_socket)
            and row.get('clock') == 'frame'
            and has_retained_audio(row)
            and row.get('recorded_start') == datetime.fromtimestamp(row['server_batch_audio_start'], timezone.utc)
            and row.get('recorded_end') == datetime.fromtimestamp(row['server_batch_audio_end'], timezone.utc)
        ):
            patch.update(recorded_start=started_at, recorded_end=finished_at)
        transaction.update(ref, patch)
        return True

    return run_transactional(client, note)


def close_server_batch_audio(
    uid: str,
    conversation_id: str,
    *,
    firestore_client=None,
    producer_token: str | None = None,
    creator_session: str | None = None,
) -> bool:
    """Publish the archive-close barrier before empty cleanup or batch handoff.

    With ``creator_session``, only the original creator can close a still-unused batch row.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def close(transaction):
        snapshot = ref.get(transaction=transaction)
        row = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or not server_batch_owned(row)
            or (
                creator_session
                and (
                    (row.get('external_data') or {}).get('recording_session_id') != creator_session
                    or row.get('server_batch_audio_received') is not False
                    or row.get('server_batch_audio_start') is not None
                    or row.get('server_batch_audio_end') is not None
                    or row.get('audio_files')
                    or row.get('has_content')
                )
            )
            or (listen_reconnect.producer(row) and row.get('status') != 'in_progress')
            or (listen_reconnect.producer(row) and listen_reconnect.producer(row).get('token') != producer_token)
            or any(row.get(key) for key in ('deleted', 'discarded', 'is_locked'))
        ):
            return False
        transaction.update(ref, {'server_batch_audio_closed': True})
        return True

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.SERVER_BATCH_AUDIO_CLOSE):
        return run_transactional(client, close)


def note_server_batch_audio_received(
    uid: str, conversation_id: str, *, firestore_client=None, producer_token: str | None = None
) -> bool:
    """Fence lease cleanup once the first frame is buffered, even before commit."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def received(transaction):
        snapshot = ref.get(transaction=transaction)
        row = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or not server_batch_owned(row)
            or (
                listen_reconnect.producer(row)
                and (row.get('status') != 'in_progress' or row.get('server_batch_audio_closed'))
            )
            or (row.get('server_batch_audio_closed') and row.get(GO_SESSION_BINDING) and no_live_audio_evidence(row))
            or not listen_reconnect.write_owned(row, producer_token)
            or any(row.get(key) for key in ('deleted', 'discarded', 'is_locked'))
        ):
            return False
        if row.get('server_batch_audio_received') is not True:
            transaction.update(ref, {'server_batch_audio_received': True})
        return True

    return run_transactional(client, received)


def claim_server_batch_lane(uid: str, conversation_id: str, *, language: str, firestore_client=None) -> dict | None:
    """Atomically promote a recording; an existing durable claim is never reset."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    def admissible(snapshot):
        row = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or any(row.get(key) for key in ('deleted', 'discarded', 'is_locked'))
            or not row.get('private_cloud_sync_enabled')
            or row.get('uses_custom_stt')
            or row.get('data_protection_level', 'enhanced') not in {'standard', 'enhanced'}
            or row.get('status') != 'in_progress'
            or row.get('source') == 'phone_call'
            or (row.get('external_data') or {}).get('onboarding_session_id')
            or row.get('record_lane_owner') not in {None, '', 'batch_live_v1'}
        ):
            return None
        return row

    @firestore.transactional
    def claim(transaction):
        row = admissible(ref.get(transaction=transaction, timeout=3))
        if row is None:
            return None
        if server_batch_owned(row):
            return row if language_compatible(row, language) else None
        patch = {
            'record_lane_owner': 'batch_live_v1',
            'external_data': {**(row.get('external_data') or {}), MARKER: True, PREVIEW_CUSTODY_MARKER: True},
            'server_batch_audio_received': False,
            'language': language,
        }
        transaction.update(ref, patch)
        return {**row, **patch}

    try:
        return run_transactional(client, claim, transient=True)
    except Exception as error:
        if not is_retryable_firestore_transaction_error(error):
            raise
        # The last commit can succeed while its reply is lost. Resolve durable
        # ownership before the receiver takes its fail-open live branch.
        row = admissible(ref.get(timeout=3))
        return row if row is not None and server_batch_owned(row) and language_compatible(row, language) else None
