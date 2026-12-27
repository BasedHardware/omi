"""Bound retries for a live phone reservation that still has no processing units."""

from datetime import datetime, timedelta, timezone
import logging

from config import server_batch, record_partial
from config.capture_retention import RETAINED_AT
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_PLAN_FIELD, has_duplicate_custody
from database.record_wal_handoff import original_blocked
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)


def pending_job_route(tx, uid, cid, session_id, source, device, *, now: datetime) -> str | None:
    """Provenance projections omit lifecycle and consent fields. Use the same snapshot as the jobs."""
    row = tx.get('conversations', f'{uid}/{cid}')
    created = row.get('created_at')
    external = row.get('external_data')
    if not (
        isinstance(created, datetime)
        and created.tzinfo is not None
        and now - timedelta(days=29) < created <= now
        and session_id
        and isinstance(external, dict)
        and external.get('recording_session_id') == session_id
        and server_batch.owned(row)
        and row.get('source') in ('omi', 'phone')
        and row.get('source') == source
        and device
        and row.get('client_device_id') == device
        and row.get('private_cloud_sync_enabled') is True
        and not any(
            row.get(key)
            for key in (
                'deleted',
                'uses_custom_stt',
                'server_batch_audio_closed',
                'finalization_job_id',
                'discarded',
                'is_locked',
                'deferred',
                'record_wal_handoff_present',
                'record_audio_closed',
                'sync_merged_into',
                'retained_without_transcription_at',
            )
        )
    ):
        return None
    if row.get('status') == 'in_progress':
        return 'open'
    # A previously admitted partial must not strand sibling files when the
    # operator disables new work. This hint never suffices to write or ACK.
    marker = row.get('record_retry_partial')
    if (
        row.get('status') == 'completed'
        and isinstance(marker, dict)
        and marker.get('version') == 1
        and marker.get('proof_sha256')
        and record_partial.partial_barrier(row)
    ):
        return 'continuation'
    return None


def _unadmitted_job(tx, uid, cid, source, device, *, now: datetime) -> str | None:
    """``closed`` or ``open`` while this exact recording's own job still waits for intake, else None.

    The upload finds jobs through the intake, which does not exist until the recording's audio is sealed
    and admitted. The job key hashes the account and the recording, so a request without a session cannot
    reach another recording's job. ``closed`` can mean the saved audio ends early: only the phone may hold
    the rest, and nothing takes it from this upload.
    """
    tx.check_privacy(uid, (cid,))
    row = tx.get('conversations', f'{uid}/{cid}')
    created = row.get('created_at')
    if not (
        isinstance(created, datetime)
        and created.tzinfo is not None
        and now - timedelta(days=29) < created <= now
        and row.get('record_lane_owner') == 'batch_live_v1'
        and row.get('source') == source
        and row.get('client_device_id') == device
        and row.get('private_cloud_sync_enabled') is True
        and RETAINED_AT not in row
        and not original_blocked(row)
        and not has_duplicate_custody(row)
        and not any(
            row.get(key)
            for key in (
                'uses_custom_stt',
                'deferred',
                'smart_merge',
                'sync_merged_from',
                'v3_audio_purge_intakes',
                'record_wal_handoff_present',
                MERGE_PLAN_FIELD,
            )
        )
    ):
        return None
    content, segment = record_identity(uid, cid)
    job = tx.get('jobs', segment)
    if (
        job.get('state') != 'record_pending'
        or job.get('owner_id') != uid
        or job.get('conversation_id') != cid
        or job.get('record_content_id') != content
    ):
        return None
    return 'closed' if row.get('record_audio_closed') is True else 'open'


async def unadmitted_wait(store, uid, cid, source, device) -> str | None:
    """Answer branch for an expired upload that must wait for its pending job, or None to refuse it. No writes."""
    now = datetime.now(timezone.utc)
    try:
        state = await run_blocking(
            db_executor, store.run_read_only, lambda tx: _unadmitted_job(tx, uid, cid, source, device, now=now)
        )
    except Exception as error:
        # An unreadable or privacy-blocked recording proves nothing, so the refusal stands.
        logger.info('event=record_unadmitted_job outcome=check_failed type=%s', type(error).__name__)
        return None
    return f'pending_{state}' if state else None
