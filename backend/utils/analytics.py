from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Callable, Mapping, Optional, TypedDict

from database import user_usage as user_usage_db
from database.legal_holds import DestructiveOperationInProgress
from database.monthly_usage_totals import UsagePublicationRootMissing
from utils.observability.fallback import record_fallback

# Far longer than a live interval is ever retried. The marker carries it in the ledger's own expiry field.
LIVE_USAGE_MARKER_LIFETIME = timedelta(days=2)


class _MetadataKwargs(TypedDict, total=False):
    usage_metadata: Mapping[str, Any]


def billable_transcription_seconds(
    last_usage_record_timestamp: Optional[float],
    last_audio_received_time: Optional[float],
    current_time: float,
    last_audio_resume_time: Optional[float] = None,
    held_seconds: Optional[Callable[[float, float], float]] = None,
) -> int:
    """Listening seconds to bill since the last usage record, clamped to the last
    audio byte actually received (#4700).

    Client keepalive pings hold the /v4/listen socket open long after the device
    stops sending audio; counting raw wall-clock time then accrues phantom
    listening minutes for hours. No audio streamed also means no STT vendor cost,
    so idle socket time must not be billed.

    `last_audio_resume_time` floors the window start: flushes that fired while
    no audio was arriving advance `last_usage_record_timestamp` through silence,
    so the first flush after audio resumes would otherwise bill the silent gap
    between that flush and the resume point (#15263).

    `held_seconds(start, end)` returns the wall-clock part of the window whose
    audio the STT cap held instead of transcribing; recovery meters it once.
    """
    return int(
        billable_transcription_window_seconds(
            last_usage_record_timestamp,
            last_audio_received_time,
            current_time,
            last_audio_resume_time,
            held_seconds=held_seconds,
        )
    )


def billable_transcription_window_seconds(
    last_usage_record_timestamp: Optional[float],
    last_audio_received_time: Optional[float],
    current_time: float,
    last_audio_resume_time: Optional[float] = None,
    held_seconds: Optional[Callable[[float, float], float]] = None,
) -> float:
    """Unrounded exposure for leases; the hourly writer applies the same window's integer floor."""
    if not last_usage_record_timestamp:
        return 0
    billable_from = last_usage_record_timestamp
    if last_audio_resume_time is not None and last_audio_resume_time > billable_from:
        billable_from = last_audio_resume_time
    billable_until = min(current_time, last_audio_received_time or current_time)
    held = held_seconds(billable_from, billable_until) if held_seconds is not None else 0
    return max(0.0, billable_until - billable_from - held)


def record_usage(
    uid: str,
    transcription_seconds: int = 0,
    words_transcribed: int = 0,
    insights_gained: int = 0,
    memories_created: int = 0,
    speech_seconds: int = 0,
    idempotency_key: Optional[str] = None,
    cost_usd: float | None = None,
    cost_status: str = 'missing',
    cost_exclusion: str | None = None,
    usage_metadata: Mapping[str, Any] | None = None,
    allowance_operation: Any = None,
    recorded_at: datetime | None = None,
):
    """Record hourly usage without failing capture on an erasure-fence refusal.

    ``recorded_at`` fixes the hour of an interval that may be written late. Its ``idempotency_key`` only has to
    recognise that interval's own retries, so its marker expires.
    """
    now = recorded_at or datetime.now(timezone.utc)
    effective_cost_exclusion = cost_exclusion or ('provider_cost_not_recorded' if cost_status != 'complete' else None)
    updates = {
        'transcription_seconds': transcription_seconds,
        'words_transcribed': words_transcribed,
        'insights_gained': insights_gained,
        'memories_created': memories_created,
        'speech_seconds': speech_seconds,
    }
    metadata_kwargs: _MetadataKwargs = {'usage_metadata': usage_metadata} if usage_metadata is not None else {}
    # Accounting must never fail a capture because erasure authorities refuse
    # publication. Catch outside the writer transaction: hourly/monthly counters
    # and the once receipt all remain uncommitted. Other write errors retain
    # their existing retry/failure semantics.
    try:
        if idempotency_key:
            user_usage_db.update_hourly_usage_once(
                uid,
                now,
                updates,
                idempotency_key,
                cost_usd=cost_usd,
                cost_status=cost_status,
                cost_exclusion=effective_cost_exclusion,
                **metadata_kwargs,
                **({'marker_expires_at': now + LIVE_USAGE_MARKER_LIFETIME} if recorded_at is not None else {}),
            )
        else:
            user_usage_db.update_hourly_usage(
                uid,
                now,
                updates,
                cost_usd=cost_usd,
                cost_status=cost_status,
                cost_exclusion=effective_cost_exclusion,
                **metadata_kwargs,
            )
    except DestructiveOperationInProgress as exc:
        record_fallback(
            component='usage_publication',
            from_mode='publish',
            to_mode='skip',
            reason='usage_root_missing' if isinstance(exc, UsagePublicationRootMissing) else 'usage_fence_blocked',
            outcome='degraded',
        )
        return
    if transcription_seconds > 0 or allowance_operation is not None:
        from utils.stt.allowance_session import current

        scope = allowance_operation if allowance_operation is not None else current.get()
        if scope is not None and scope.uid == uid:
            try:
                scope.billed(transcription_seconds)
            except Exception:
                logging.getLogger(__name__).warning('event=free_allowance_lease decision=settlement_unavailable')


def record_sync_v1_usage(uid: str, **usage: Any):
    """Sync v1's existing counters plus explicit managed-source provenance.

    Provider acceptance and successful-segment speech are not available here;
    the shadow projection is estimated and keeps that gap visible.
    """
    return record_usage(uid, **usage, usage_metadata={'funding': 'omi', 'provider': 'unknown', 'source': 'sync_v1'})
