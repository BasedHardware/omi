"""Bound retries for a live phone reservation that still has no processing units."""

from datetime import datetime, timedelta, timezone

from config import server_batch


def can_wait_for_jobs(row, session_id, *, now: datetime) -> bool:
    """Never an admission or receipt. The caller has already checked the session binding."""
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
        and row.get('client_device_id')
        and row.get('private_cloud_sync_enabled') is True
        and not any(
            row.get(key)
            for key in (
                'deleted',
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
