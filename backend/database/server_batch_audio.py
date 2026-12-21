"""Committed original-audio content and bounds for server batch capture."""

import math
from datetime import datetime, timezone
from typing import Literal

from google.cloud import firestore

from config import listen_reconnect
from config.server_batch import (
    MARKER,
    PREVIEW_CUSTODY_MARKER,
    has_retained_audio,
    language_compatible,
    owned as server_batch_owned,
)
from database._client import get_firestore_client, run_transactional, is_retryable_firestore_transaction_error
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.home_feed_writer import note_stored_conversation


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
            if row.get('status') != 'in_progress' or row.get('server_batch_audio_closed'):
                return False
        first = min(start, row.get('server_batch_audio_start', start))
        last = max(end, row.get('server_batch_audio_end', end))
        started_at, finished_at = datetime.fromtimestamp(first, timezone.utc), datetime.fromtimestamp(
            last, timezone.utc
        )
        patch = {
            'server_batch_audio_start': first,
            'server_batch_audio_end': last,
            'started_at': started_at,
            'finished_at': finished_at,
            'has_content': True,
            'server_batch_audio_received': True,
        }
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
