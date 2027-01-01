"""Shared boundary arithmetic; callers supply their observed timeline coverage."""

from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any, Mapping

from config.server_batch import language_compatible, owned, has_audio
from config import listen_reconnect

from config.recorded_time_tolerances import (
    CONTINUE_GAP_SECONDS as DEFAULT_GAP_SECONDS,
    MAX_EPISODE_SECONDS as MAX_CONVERSATION_TIMEOUT_SECONDS,
)

MEETING_END_GRACE_SECONDS = DEFAULT_GAP_SECONDS


def gap_splits(seconds: float, timeout: float = DEFAULT_GAP_SECONDS) -> bool:
    return seconds >= timeout


def intervals_connect(start: float, end: float, other_start: float, other_end: float) -> bool:
    return not gap_splits(max(start - other_end, other_start - end))


def _utc_datetime(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def calendar_continuity_window(context: Mapping[str, Any]) -> tuple[datetime, datetime] | None:
    """Use the scheduled end; duration is only a fallback for older receipts."""
    start = _utc_datetime(context.get('start_time'))
    if start is None:
        return None
    end = _utc_datetime(context.get('end_time'))
    if end is None:
        duration = context.get('duration_minutes')
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration <= 0:
            return None
        if isinstance(duration, float) and not isfinite(duration):
            return None
        # Oversized positive durations still receive the four-hour cap below,
        # rather than overflowing datetime and falling back to two minutes.
        latest = datetime.max.replace(tzinfo=timezone.utc)
        end = latest if duration >= (latest - start).total_seconds() / 60 else start + timedelta(minutes=duration)
    return (start, end) if end > start else None


def calendar_continuity_identity(row: Mapping[str, Any]) -> tuple[str, str] | None:
    """An existing event id whose scheduled window still needs a server-side read."""
    external = row.get('external_data')
    external = external if isinstance(external, Mapping) else {}
    context = external.get('calendar_meeting_context')
    context = context if isinstance(context, Mapping) else {}
    if calendar_continuity_window(context) is not None:
        return None
    event_id = context.get('calendar_event_id') or external.get('calendar_event_id')
    source = context.get('calendar_source') or external.get('calendar_source') or 'system_calendar'
    link = row.get('calendar_event')
    if not event_id and isinstance(link, Mapping):
        event_id, source = link.get('event_id'), 'google'
    if not isinstance(event_id, str) or not event_id or event_id == 'screen-activity' or source == 'screen_activity':
        return None
    return (event_id, source) if isinstance(source, str) else None


def continuation_timeout(row: Mapping[str, Any], timeout: float = DEFAULT_GAP_SECONDS) -> float:
    """A stored calendar identity extends silence only through its scheduled window.

    The window never shortens the caller's ordinary or user-configured deadline.
    No meeting-treatment eligibility gate: that gate controls summarization, not
    capture ownership. Empty generations retain their ordinary deletion deadline.
    """
    segments = row.get('transcript_segments')
    if not (row.get('has_content') or row.get('photos') or (isinstance(segments, list) and segments)):
        # Raw compressed empty transcripts are nonempty blobs. The metadata-only
        # lookup must use the durable marker, never the blob's truthiness.
        return timeout
    external = row.get('external_data')
    context = external.get('calendar_meeting_context') if isinstance(external, Mapping) else None
    if not isinstance(context, Mapping):
        return timeout
    event_id = context.get('calendar_event_id')
    if not event_id or event_id == 'screen-activity' or context.get('calendar_source') == 'screen_activity':
        return timeout

    window = calendar_continuity_window(context)
    from utils.conversations.recorded_time import recorded_end

    finish = recorded_end(row)
    if window is None or finish is None:
        return timeout
    start, end = window
    remaining = (end - finish).total_seconds() + MEETING_END_GRACE_SECONDS
    if finish < start or remaining <= 0:
        return timeout
    return max(timeout, min(remaining, MAX_CONVERSATION_TIMEOUT_SECONDS))


def resumable_continuation(
    row: Mapping[str, Any],
    *,
    source: str,
    device_id: str | None,
    arrival_at: datetime,
    timeout: int,
    language: str | None = None,
    allow_server_batch: bool = True,
) -> bool:
    """Unknown device is a partition, not permission to join another device."""
    from utils.conversations.recorded_time import recorded_end

    finish = recorded_end(row)
    if owned(row) and has_audio(row):
        # A committed original-audio bound proves activity even before batch STT
        # has produced any placed segments. Arrival alone never grants continuity.
        audio_end = datetime.fromtimestamp(row['server_batch_audio_end'], timezone.utc)
        finish = max(finish, audio_end) if finish is not None else audio_end
    if not allow_server_batch:
        if owned(row):
            return False
    if language is not None:
        if not language_compatible(row, language):
            return False
    return (
        row.get('status') == 'in_progress'
        and not (owned(row) and row.get('server_batch_audio_closed'))
        and not listen_reconnect.grace_expired(row, arrival_at)
        and listen_reconnect.producer(row).get('phase') != 'ended'
        and not any(
            row.get(key)
            for key in (
                'deleted',
                'discarded',
                'is_locked',
                'v3_audio_erased',
                'v3_audio_purge_pending',
                'v3_recording_ids',
                'deleted_spans',
                'send_blocked_spans',
                'v3_claims_transferred_to',
                'v3_recording_text_erased',
                'is_deleted',
                'v3_owner_deleted',
                'v3_text_erased',
                'sync_merged_into',
            )
        )
        and row.get('source') == source
        and row.get('client_device_id') == device_id
        and isinstance(finish, datetime)
        and not gap_splits((arrival_at - finish).total_seconds(), continuation_timeout(row, timeout))
    )
