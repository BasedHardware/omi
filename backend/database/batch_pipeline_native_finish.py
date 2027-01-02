"""Proof checks for native Finish and recovery after transcript projection."""

from collections.abc import Mapping
from datetime import datetime, timezone

from config import listen_reconnect, server_batch
from config.capture_retention import RETAINED_AT
from config.record_audio import record_identity
from config.record_wal_duplicate import has_retained_custody
from database import recording_sessions
from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION
from database.live_producer import VERSION as LIVE_PRODUCER_VERSION
from models.finalization_owner import python_owns_finalization
from utils.batch_pipeline.scheduler import owner_key
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.sync import capture_end
from utils.conversations.v3.live import FINISH_FIELDS, FINISH_RECORDING_FIELD, FINISH_WINDOW_FIELD, active
from utils.conversations.v3.policy import (
    NATIVE_MANUAL_INPUT_REVISION,
    NATIVE_MANUAL_PROOF,
    NATIVE_MANUAL_READY,
    NATIVE_MANUAL_STOP,
    native_manual_binding,
)


def upload_revision(job) -> int | None:
    legacy = job.get('record_input_upload_revision')
    explicit = job.get(NATIVE_MANUAL_INPUT_REVISION)
    if type(explicit) is not int or explicit < 1:
        return None
    if legacy is not None and (type(legacy) is not int or explicit != legacy):
        return None
    return explicit


def unit_matches(job, entry, binding, sibling, expected_revision, sealed_at):
    return upload_revision(job) == expected_revision and sealed_unit_matches(job, entry, binding, sibling, sealed_at)


def sealed_unit_matches(job, entry, binding, sibling, sealed_at):
    parts = entry.get('projection_parts')
    count = entry.get('projection_part_count')
    return (
        job.get('record_sealed_at') == sealed_at
        and job.get('owner_id') == binding.owner_id
        and job.get('privacy_generation') == binding.privacy_generation
        and job.get('result') is not None
        and job.get('result') == entry.get('result')
        and entry.get('owner_key') == owner_key(binding.owner_id)
        and entry.get('segment_id') == sibling
        and entry.get('capture_at') == job.get('capture_at')
        and entry.get('projection_state') in {'ready', 'completed'}
        and not entry.get('projection_redriven_at')
        and (
            not parts
            and count is None
            or type(count) is int
            and count > 0
            and count == len(parts or {})
            and set(parts or {}) == {str(index) for index in range(count)}
        )
    )


def receipts_match(target, receipts):
    # Match original destinations, before _visible follows donor redirects and deduplicates.
    return bool(
        receipts
        and all(
            receipt.get('state') == 'ready'
            and receipt.get('conversation_id') == target
            and not any(receipt.get(key) for key in ('disposition', 'privacy_reason', 'size_rollover_outputs'))
            for receipt in receipts
        )
    )


def manual_proof(row, upload_revision, sealed_at):
    return {
        'v3_manual_end': True,
        NATIVE_MANUAL_READY: upload_revision,
        NATIVE_MANUAL_PROOF: {'seal': sealed_at, 'intent': row.get(NATIVE_MANUAL_STOP)},
    }


def ready_patch(row, upload_revision, sealed_at, now):
    if (
        row.get(NATIVE_MANUAL_READY) is not None
        or row.get('v3_manual_end')
        or capture_end.seal_barrier(row) is not None
    ):
        return None
    patch = {
        **manual_proof(row, upload_revision, sealed_at),
        'v3_pending': True,
        'v3_pending_since': row.get('v3_pending_since') or datetime.fromtimestamp(now, timezone.utc),
    }
    return patch if native_manual_binding({**row, **patch}) else None


def requested_finish_patch(transaction, collection, cid, row, silent, session, now):
    window_id = row.get(FINISH_WINDOW_FIELD)
    revision = upload_revision(session.job) or session.job.get('record_input_upload_revision')
    if (
        row.get(NATIVE_MANUAL_STOP)
        or not (window_id or row.get(FINISH_RECORDING_FIELD))
        or not row.get('v3_manual_end_requested')
        or row.get('v3_manual_end')
        or any(row.get(k) for k in ('record_audio_partial', 'record_upload_failed', 'is_locked'))
        or row.get('data_protection_level') == 'private'
        or (revision is not None and revision != row.get('record_upload_revision'))
    ):
        return {}
    if row.get('sync_merged_into'):
        # A redirect proves custody, but the survivor may contain speech beyond this recording's cut.
        return {'v3_manual_end_requested': False} if row.get(FINISH_RECORDING_FIELD) is True else {}
    if row.get('deleted') or not row.get('recording') or row.get('status') != 'completed' or not row.get('finished_at'):
        return {}
    clock = datetime.fromtimestamp(now, timezone.utc)
    if silent and not window_id:
        if row.get('discarded'):
            return {'v3_manual_end_requested': False}
    elif silent:
        window = collection.document(window_id).get(transaction=transaction, field_paths=FINISH_FIELDS).to_dict() or {}
        if (
            row.get('discarded')
            or not active([window], clock)
            or window.get('is_locked')
            or row['finished_at'] < (window.get('finished_at') or row['finished_at'])
            or cid not in (window.get('v3_recording_ids') or ())
        ):
            return {'v3_manual_end_requested': False}
    elif row.get('discarded') or not row.get('record_projection_revision'):
        return {}
    return {
        'v3_manual_end': True,
        'v3_pending': True,
        'v3_pending_since': row.get('v3_pending_since') or clock,
        **({'v3_manual_finish_empty': True} if silent else {}),
    }


def prepare_recovery(client, transaction, binding, row, sealed_at, input_revision, now):
    """Read before projection writes. Only a drained, fully transcribed recovery can replace the socket callback."""
    uid, cid = binding.owner_id, binding.target_conversation_id
    external = row.get('external_data')
    producer = listen_reconnect.producer(row)
    if not isinstance(external, Mapping) or not listen_reconnect.grace_expired(row, now):
        return None
    content, first = record_identity(uid, cid)
    sid = external.get('recording_session_id')
    job_id = row.get('finalization_job_id')
    revision = row.get('finalization_revision')
    upload = row.get('record_upload_revision')
    if (
        not isinstance(sid, str)
        or not isinstance(job_id, str)
        or not all(key.strip() and '/' not in key and len(key.encode()) <= 256 for key in (sid, job_id))
        or binding.content_id != content
        or binding.job_id != 'bp_' + content
        or binding.segment_ids[0] != first
        or row.get('id') != cid
        or row.get('owner_id', uid) != uid
        or row.get('uid', uid) != uid
        or row.get('source') != binding.source
        or row.get('client_device_id') != binding.client_device_id
        or row.get('recording') is not True
        or not python_owns_finalization(row)
        or row.get('finalization_status') != 'completed'
        or type(revision) is not int
        or revision < 1
        or row.get('status') != 'completed'
        or not server_batch.owned(row)
        or not server_batch.has_audio(row)
        or row.get('private_cloud_sync_enabled') is not True
        or row.get('data_protection_level', 'enhanced') != binding.data_protection_level
        or row.get('server_batch_audio_closed') is not True
        or row.get('record_audio_closed') is not True
        or not row.get('record_projection_revision')
        or row.get('record_sealed_at') != sealed_at
        or type(upload) is not int
        or upload < 1
        or (input_revision is not None and (type(input_revision) is not int or input_revision != upload))
        or RETAINED_AT in row
        or has_retained_custody(row)
        or LIVE_PRODUCER_VERSION in row
        or any(
            row.get(key)
            for key in (
                'record_upload_sessions',
                'record_audio_partial',
                'record_upload_failed',
                'record_audio_removal_pending',
                'deleted',
                'discarded',
                'is_locked',
                'deferred',
                'uses_custom_stt',
                'sync_merged_into',
                'record_wal_handoff_present',
                NATIVE_MANUAL_STOP,
            )
        )
        or producer.get('recording_session_id') != sid
        or not producer.get('origin_id')
        or producer.get('origin_id') != external.get('recording_origin_id')
        or not isinstance(producer.get('token'), str)
        or not producer['token']
    ):
        return None

    # Disconnect expires the session lease after draining. The producer's
    # older crash-recovery lease can still be in the future.
    envelope = recording_sessions.prepare_recovered_completion(
        client, transaction, uid, cid, sid, producer['token'], now
    )
    if envelope is None:
        return None
    job = client.collection(FINALIZATION_JOBS_COLLECTION).document(job_id).get(transaction=transaction).to_dict() or {}
    if (
        not python_owns_finalization(job)
        or job.get('uid') != uid
        or job.get('conversation_id') != cid
        or job.get('finalization_revision') != revision
        or job.get('processing_trigger') != ProcessingTrigger.SERVER_RECOVERY.value
        or job.get('status') != 'completed'
        or job.get('terminal_outcome') != 'success'
        or job.get('finalization_outcome') != 'server_batch_capture'
        or job.get('fanout_status') != 'completed'
        or type(job.get('lease_epoch')) is not int
        or job['lease_epoch'] < 1
        or job.get('fanout_lease_epoch') != job['lease_epoch']
    ):
        return None
    return envelope
