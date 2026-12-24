"""Committed original-audio content and bounds for server batch capture."""

import math
from datetime import datetime, timezone
from typing import Any, Literal

from google.cloud import firestore

from config import listen_reconnect
from config.capture_retention import RETAINED_AT
from config.server_batch import (
    MARKER,
    PREVIEW_CUSTODY_MARKER,
    has_retained_audio,
    language_compatible,
    owned as server_batch_owned,
)
from database._client import get_firestore_client, run_transactional, is_retryable_firestore_transaction_error
from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.go_conversation_purge import GO_SESSION_BINDING
from database.home_feed_writer import note_stored_conversation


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


def go_upload_without_live_audio(row: dict[str, Any]) -> bool:
    """A bound Go upload with no evidence of a separate live or pusher obligation.

    This alone cannot exempt a recording from registration. The producer or the
    missing-window transaction must also fence a late first commit.
    """
    return bool(
        row.get(GO_SESSION_BINDING)
        and server_batch_owned(row)
        and row.get('status') in {'processing', 'completed'}
        and not row.get('server_batch_audio_received')
        and not has_retained_audio(row)
        and RETAINED_AT not in row
        and not any(
            row.get(key)
            for key in (
                'record_upload_revision',  # Opening an upload session alone can advance it.
                'record_wal_handoff_present',
                'record_upload_failed',
                'record_upload_sessions',
                'record_audio_partial',
            )
        )
    )


def close_missing_window(uid, conversation_id, job_id, generation, epoch, *, go_session_id=None, firestore_client=None):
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
                or not go_upload_without_live_audio(row)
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
            or not job.get('live_archive_wait_started_at')
        ):
            return False
        if not row.get('server_batch_audio_closed'):
            transaction.update(ref, {'server_batch_audio_closed': True})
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
    producer_token: str | None = None
) -> bool | Literal['finalized']:
    """Retain audio-only content after a committed original-audio window.

    Window/reconnect bounds merge monotonically in the same transaction that
    fences empty cleanup. Only the owning producer can distinguish a bound
    finalization from a refusal, using that same transaction snapshot.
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
        if (
            not snapshot.exists
            or not server_batch_owned(row)
            or not listen_reconnect.write_owned(row, producer_token)
            or not row.get('private_cloud_sync_enabled')
            or row.get('uses_custom_stt')
            or row.get('data_protection_level', 'enhanced') not in {'standard', 'enhanced'}
            or any(row.get(key) for key in ('deleted', 'discarded', 'is_locked'))
        ):
            return False
        late = row.get('status') in {'processing', 'completed'}
        if producer_token:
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
            producer_token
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
    uid: str, conversation_id: str, *, firestore_client=None, producer_token: str | None = None
) -> bool:
    """Publish the archive-close barrier before empty cleanup or batch handoff."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def close(transaction):
        snapshot = ref.get(transaction=transaction)
        row = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or not server_batch_owned(row)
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
            or (row.get('server_batch_audio_closed') and go_upload_without_live_audio(row))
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
