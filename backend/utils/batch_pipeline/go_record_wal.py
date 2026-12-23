"""Proofs for new Record WALs. Native recordings never enter ordinary sync admission."""

from datetime import datetime, timezone

from config.batch_pipeline_language import batch_admission_language
from config.go_batch import sync_target_parity_enabled
from config.record_audio import require_record_audio_barrier
from utils.batch_pipeline import go_session
from utils.batch_pipeline.capture_decode import decode_units


def sync_target(target, user, source, device, context):
    """Only ordinary sync-owned audio. Desktop replacement and end checkpoints need different writers."""
    session = context.get('recording_session_id')
    language, exclusion = batch_admission_language(user, target)
    return (
        target.get('record_lane_owner') == 'batch_sync_v1'
        and not exclusion
        and language == target.get('language')
        and language not in (None, '', 'multi')
        and not (target.get('external_data') or {}).get('server_batch_only')
        and isinstance(target.get('started_at'), datetime)
        and source != 'desktop'
        and target.get('source') == source
        and bool(device)
        and target.get('client_device_id') == device
        and (not session or (target.get('external_data') or {}).get('recording_session_id') == session)
        and target.get('private_cloud_sync_enabled') is True
        and not any(
            target.get(field)
            for field in (
                'deleted',
                'discarded',
                'sync_merged_into',
                'uses_custom_stt',
                'record_wal_handoff_present',
                'record_audio_partial',
                'record_upload_failed',
                'server_batch_only',
            )
        )
        and not any(
            context.get(field)
            for field in (
                'end_id',
                'capture_clock_policy',
                'capture_source_conversation_id',
                'upload_recovered',
            )
        )
    )


SYNC_TARGET_REFUSALS = (
    'gone',
    'discarded',
    'privacy',
    'custody',
    'custom_stt',
    'desktop',
    'end_checkpoint',
    'clock',
    'source',
    'device',
    'session',
    'lock',
)


def sync_target_refusal(target, source, device, locked, context) -> str | None:
    """Why a moved owner's upload may not join its ``batch_sync_v1`` conversation, or None when it may.

    The marker only records who served an earlier upload; Go already takes the same conversation
    unmarked. So lane, language and progress flags are not asked. What stays is the proof that this
    audio belongs here: source, device, session, lock state and a start time (``contains_unit``
    then checks each unit), and the targets that need another writer or must not receive audio.
    """
    session = context.get('recording_session_id')
    checks = (
        not target or target.get('deleted') or target.get('sync_merged_into'),
        target.get('discarded'),
        target.get('private_cloud_sync_enabled') is False,
        target.get('record_wal_handoff_present'),
        target.get('uses_custom_stt'),
        source == 'desktop',
        context.get('end_id'),
        context.get('capture_clock_policy')
        or context.get('capture_source_conversation_id')
        or not isinstance(target.get('started_at'), datetime),
        target.get('source') != source,
        not device or target.get('client_device_id') != device,
        session and (target.get('external_data') or {}).get('recording_session_id') != session,
        bool(target.get('is_locked')) != bool(locked),
    )
    return next((cause for cause, refused in zip(SYNC_TARGET_REFUSALS, checks, strict=True) if refused), None)


def overlaps_target(target, unit, capture):
    # Workerd strips targets on untrusted captures. Its first session otherwise
    # creates a placeholder instead of binding a non-overlapping conversation.
    finish = target.get('finished_at')
    return (
        not getattr(unit, 'recovery_id', None)
        and target['started_at'].timestamp() <= capture + unit.duration_seconds
        and (finish is None or finish.timestamp() >= capture)
    )


def contains_unit(target, unit, capture):
    """Whether every sample lies in the conversation's time. A conversation with no end proves nothing.

    Compared as datetimes, so an exact boundary survives float seconds at the stored precision.
    """
    start, finish = target.get('started_at'), target.get('finished_at')
    first, last = (datetime.fromtimestamp(at, timezone.utc) for at in (capture, capture + unit.duration_seconds))
    return (
        not getattr(unit, 'recovery_id', None)
        and isinstance(start, datetime)
        and isinstance(finish, datetime)
        and start <= first
        and last <= finish
    )


def completed_native(tx, uid, cid, content, segment, row, generation, pin):
    """Only a closed, successfully published recording at this exact generation and seal."""
    if row.get('discarded') or row.get('record_audio_partial') or row.get('record_upload_failed'):
        return None
    from utils.sync.record_token_lease import upload_session

    # The request itself holds a non-appending custody lease during proof.
    # Other uploaders, including a concurrent late append, still block settlement.
    own = upload_session(uid, cid)
    if own and set(row.get('record_upload_sessions') or {}) == {own}:
        row = row.copy()
        row.pop('record_upload_sessions')
    try:
        barrier = require_record_audio_barrier(row)
    except ValueError:
        return None
    revision = barrier['record_upload_revision']
    fence = tx.get('content', f'{uid}/{content}')
    handle = fence.get('job_id')
    if (
        not pin.admits_go
        or type(revision) is not int
        or revision < 1
        or fence.get('engine') != 'go'
        or fence.get('kind') != 'native_record'
        or fence.get('status') != 'go_session_receipt'
        or fence.get('engine_epoch') != pin.epoch
        or fence.get('upload_revision') != revision
        or not isinstance(handle, str)
        or not go_session.is_handle(handle)
        or not fence.get('claim_token')
    ):
        return None
    job = tx.get('jobs', segment)
    marker = job.get('go_native_record') or {}
    if (
        job.get('state') != 'committed'
        or job.get('owner_id') != uid
        or job.get('conversation_id') != cid
        or job.get('record_content_id') != content
        or job.get('privacy_generation') != generation
        or job.get('partial_coordinator')
        or marker.get('handle') != handle
        or marker.get('failed_segments') != 0
        or not marker.get('completed_at')
        or any(marker.get(k) != fence[k] for k in ('claim_token', 'engine_epoch', 'upload_revision'))
    ):
        return None
    return handle, fence['claim_token'], marker['completed_at']


def native_unit_count(uid, paths, handle):
    """Match the complete native handle, including the five-minute Finish packing."""
    if not paths or len(set(paths)) != len(paths):
        return None
    for seconds in (3600, 300):
        keys = set()
        can_split = False
        for unit in decode_units(paths, max_seconds=seconds):
            key = go_session.chunk_key(uid.encode(), unit.wav, unit.capture_at)
            if key in keys or len(keys) >= go_session.MAX_UPLOAD_CHUNKS:
                return None
            keys.add(key)
            can_split |= unit.duration_seconds > 300
        if keys and go_session.upload_handle(sorted(keys)) == handle:
            return len(keys)
        if not can_split:
            break
    return None


def still_owned(store, uid, cid, content_id, pin, generation, target):
    """Do not send on a stale authorization after decoding or owner enrollment."""
    from database.batch_engine_pin import EXTERNAL_PIN, read_pin, requires_python_byok
    from database.batch_pipeline_privacy import privacy_owner_key, read_batch_owner_snapshot

    def read(tx):
        owner = tx.get('owners', privacy_owner_key(uid))
        if owner.get(EXTERNAL_PIN) is not True or read_pin(owner) != pin or tx.get('content', f'{uid}/{content_id}'):
            return False
        snapshots = {}
        read_batch_owner_snapshot(
            tx.client,
            tx.transaction,
            uid,
            conversation_ids=(cid,),
            expected_generation=generation,
            snapshots=snapshots,
            read_budget=tx.read_budget,
        )
        user = snapshots['user']
        return (
            not requires_python_byok(user)
            and user.get('private_cloud_sync_enabled', True)
            and snapshots['conversations'][cid] == target
            and (
                sync_target_parity_enabled() or batch_admission_language(user, target) == (target.get('language'), None)
            )
        )

    return store.run_read_only(read)
