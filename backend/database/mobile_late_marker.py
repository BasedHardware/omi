"""Evidence of an empty mobile preview close, never a receipt or permission to restore."""

from datetime import datetime, timedelta
import re

from config.record_wal_identity import MAX_FILES
from config import listen_reconnect, mobile_late_upload, server_batch
from config.capture_retention import RETAINED_AT
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_PLAN_FIELD, has_retained_custody
from database.batch_engine_pin import EXTERNAL_PIN, InvalidEnginePin, read_pin
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed, privacy_owner_key
from database.batch_pipeline_record_lease_recovery import recovery_segment
from database.batch_pipeline_store import FirestoreTransaction
from database.go_conversation_purge import GO_SESSION_BINDING
from models.finalization_owner import python_owns_finalization
from utils.sync.stage import current_stage

FIELD = 'mobile_late_upload'


def python_epoch(owner: dict) -> int | None:
    # read_pin reserves zero for the implicit Python owner. Never infer a
    # completed handback from the engine alone.
    if EXTERNAL_PIN in owner or 'go_batch_handback_cursor' in owner:
        return None
    try:
        pin = read_pin(owner)
    except InvalidEnginePin:
        return None
    return pin.epoch if pin.engine == 'python' else None


def pending_matches(session: dict, *, pending: bool) -> bool:
    # One coordinator must cover the entire pending set in a single upload.
    if 'capture_end' not in session:
        return not pending
    capture = session['capture_end']
    count = capture.get('pending_wals') if isinstance(capture, dict) else None
    return type(count) is int and (1 <= count <= MAX_FILES if pending else count == 0)


def _empty_clock(row, now):
    # Listen samples created/start/finish separately at row creation. None of
    # those placeholders is an end bound for a later upload.
    created, start, finish = (row.get(key) for key in ('created_at', 'started_at', 'finished_at'))
    return (
        all(isinstance(t, datetime) and t.tzinfo is not None for t in (created, start, finish))
        and now - timedelta(days=29) < start <= finish <= now
        and timedelta(0) <= start - created < timedelta(seconds=1)
        and finish - start < timedelta(seconds=1)
        and row.get('clock') in (None, 'legacy', 'live_capture')
        and row.get('capture_time_trust') is None
        and (row.get('recorded_start'), row.get('recorded_end')) in ((None, None), (start, start), (start, finish))
        and row.get('sync_recorded_end_at') is None
        and row.get('last_speech_at') is None
        and not row.get('audio_timeline')
    )


def empty_preview(row, now):
    # Callers check decoded content separately. Compressed [] is a nonempty blob.
    until = row.get('mobile_batch_wait_until')
    return (
        isinstance(until, datetime)
        and until.tzinfo is not None
        and until <= now
        and _empty_clock(row, now)
        and type(row.get('record_upload_revision', 0)) is int
        and row.get('record_upload_revision', 0) == 0
        and row.get('status') == 'in_progress'
        and row.get('source') in ('omi', 'phone')
        and row.get('client_platform') in ('ios', 'android')
        and isinstance(row.get('client_device_id'), str)
        and re.fullmatch(row['client_platform'] + r'_[a-f0-9]{8}', row['client_device_id']) is not None
        and row.get('private_cloud_sync_enabled') is True
        and row.get('data_protection_level') == 'enhanced'
        and row.get('server_batch_audio_start') is None
        and row.get('server_batch_audio_end') is None
        and server_batch.proven_empty(row)
        and python_owns_finalization(row)
        and GO_SESSION_BINDING not in row
        and RETAINED_AT not in row
        and not has_retained_custody(row)
        and not any(
            row.get(k)
            for k in (
                'deleted',
                'discarded',
                'is_locked',
                'deferred',
                'uses_custom_stt',
                'listen_finalization_requires_byok',
                'sync_merged_into',
                'sync_merged_from',
                'has_content',
                'photos',
                'audio_files',
                'finalization_job_id',
                'record_projection_revision',
                'record_wal_handoff_present',
                'record_audio_partial',
                'record_retry_partial',
                'record_retry_last',
                'sync_content_revision',
                'live_producer_version',
                MERGE_PLAN_FIELD,
            )
        )
    )


def _marker(client, tx, ref, row, sid, session, now, *, pending):
    uid, cid = ref.parent.parent.id, ref.id
    producer = listen_reconnect.producer(row)
    token = producer.get('token')
    sequence = session.get('lifecycle_sequence')
    external = row.get('external_data') or {}
    if (
        type(producer.get('version')) is not int
        or FIELD in session
        or 'record_retry_window' in session
        or 'mobile_late_claim' in session
        or 'retry_window_start' in producer
        or 'retry_window_end' in producer
        or not pending_matches(session, pending=pending)
        or type(session.get('schema_version')) is not int
        or session.get('schema_version') != 1
        or type(session.get('lifecycle_version')) is not int
        or session.get('lifecycle_version') != 1
        or session.get('lifecycle_phase') != 'in_progress'
        or session.get('mapping_conflict')
        or 'live_producer_token' in session
        or type(sequence) is not int
        or not 0 <= sequence < 2**63 - 1
        or session.get('uid') != uid
        or row.get('uid', uid) != uid
        or session.get('conversation_id') != cid
        or row.get('id') != cid
        or session.get('recording_session_id') != sid
        or external.get('recording_session_id') != sid
        or producer.get('recording_session_id') != sid
        or producer.get('origin_id') != (external.get('recording_origin_id') or cid)
        or producer.get('phase') != 'ended'
        or producer.get('drained') is not True
        or session.get('listen_producer_token') != token
        or not isinstance(token, str)
        or not token
        or not isinstance(row.get('language'), str)
        or not 0 < len(row['language']) <= 32
    ):
        return None

    # Empty producers stamp the same instant on disconnect and lease release.
    # A grace deadline, an expired lease or the rotation ceiling alone is not an end.
    start, end, boundary = row.get('started_at'), producer.get('deadline_at'), producer.get('boundary_at')
    lease = producer.get('lease_expires_at')
    if not (
        isinstance(start, datetime)
        and isinstance(end, datetime)
        and isinstance(boundary, datetime)
        and isinstance(lease, datetime)
        and all(t.tzinfo is not None for t in (start, end, boundary, lease))
        and start < end <= boundary
        and row['finished_at'] <= end <= now
        and end == session.get('lease_expires_at')
        and timedelta(0) <= lease - end <= timedelta(seconds=listen_reconnect.LEASE_SECONDS)
    ):
        return None
    snapshots = {}
    batch = FirestoreTransaction(client, 'batch_pipeline_' + current_stage(), tx)
    try:
        generation = assert_batch_write_allowed(
            client, tx, uid, conversation_ids=(cid,), live=True, snapshots=snapshots, allow_token_mint=False
        )
        epoch = python_epoch(batch.get('owners', privacy_owner_key(uid)))
    except BatchPrivacyBlocked:
        return None
    user = snapshots['user']
    if (
        epoch is None
        or user.get('data_protection_level', 'enhanced') != 'enhanced'
        or user.get('private_cloud_sync_enabled', True) is not True
    ):
        return None
    content, segment = record_identity(uid, cid)
    if any(
        batch.get_existing(table, key) is not None
        for table, key in (
            ('jobs', segment),
            ('jobs', recovery_segment(uid, cid)),
            ('intakes', 'bp_' + content),
            ('content', f'{uid}/{content}'),
        )
    ):
        return None
    return {
        'version': 1,
        'reason': 'pending_wals' if pending else 'empty_closed',
        'file_count': session['capture_end']['pending_wals'] if pending else 1,
        'conversation_id': cid,
        'privacy_generation': generation,
        'batch_engine_epoch': epoch,
        'sequence': sequence if pending else sequence + 1,
        'source': row['source'],
        'client_device_id': row['client_device_id'],
        'client_platform': row['client_platform'],
        'language': row['language'],
        'started_at': start,
        'finished_at': end,
        'marked_at': now,
        'producer_token': token,
    }


def empty_patch(client, tx, ref, row, sid, session, now):
    if not mobile_late_upload.enabled() or not empty_preview(row, now):
        return {}
    marker = _marker(client, tx, ref, row, sid, session, now, pending=False)
    return {FIELD: marker} if marker else {}


def mark_pending(client, tx, ref, row, now) -> bool:
    if not mobile_late_upload.enabled() or not empty_preview(row, now):
        return False
    sid = (row.get('external_data') or {}).get('recording_session_id')
    if not isinstance(sid, str) or not sid or '/' in sid:
        return False
    session_ref = ref.parent.parent.collection('recording_sessions').document(sid)
    session = session_ref.get(transaction=tx).to_dict() or {}
    marker = _marker(client, tx, ref, row, sid, session, now, pending=True)
    if not marker:
        return False
    tx.update(session_ref, {FIELD: marker})
    return True
