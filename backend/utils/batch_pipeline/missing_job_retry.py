"""Bound retries for a live phone reservation that still has no processing units."""

from datetime import datetime, timedelta

from config import server_batch


def can_wait_for_jobs(tx, uid, cid, session_id, source, device, *, now: datetime) -> bool:
    """Provenance projections omit lifecycle and consent fields. Use the same snapshot as the jobs."""
    row = tx.get('conversations', f'{uid}/{cid}')
    created = row.get('created_at')
    external = row.get('external_data')
    return bool(
        isinstance(created, datetime)
        and created.tzinfo is not None
        and now - timedelta(days=29) < created <= now
        and session_id
        and isinstance(external, dict)
        and external.get('recording_session_id') == session_id
        and server_batch.owned(row)
        and row.get('status') == 'in_progress'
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
    )
