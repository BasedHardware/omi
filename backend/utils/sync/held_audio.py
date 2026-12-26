"""Playback audio of a cap-held recording: recovery erases the held copy next, so a failed upload is never skipped."""

from __future__ import annotations

from functools import partial
from typing import Any, Optional

from google.api_core.exceptions import Forbidden, Unauthorized

from utils.batch_pipeline.projection_errors import projection_exception_transient
from utils.sync.merge_audio import StoreRetryable, store_intake_audio


def _retry(checkpoint: dict, error: BaseException) -> bool:
    """Retry a passing failure, and mark a lasting one so the hold is kept."""
    # The batch store waits out a refused access for a day. Recovery has no such limit, so waiting would hold the notes
    # back for good: the words finish, and the held copy stays.
    if projection_exception_transient(error) and not isinstance(error, (Forbidden, Unauthorized)):
        return True
    checkpoint['playback_unsaved'] = True
    return False


def store(
    checkpoint: Optional[dict],
    incoming: dict,
    uid: str,
    timestamp: float,
    audio_bytes: Optional[bytes],
    data_protection_level: str,
    survivors: list,
    transcript_segment_count: int,
    private_cloud_sync_enabled: bool,
    conversation_id: str,
    **timing: Any,
) -> None:
    checkpoint = {} if checkpoint is None else checkpoint
    if not survivors:
        # A replay: its words landed with an earlier attempt whose upload may have failed.
        owed = checkpoint.get('playback') or []
        survivors = incoming['transcript_segments'] if owed is True else owed
        transcript_segment_count = len(survivors) + (owed is not True)
    if not private_cloud_sync_enabled or not survivors:
        return
    if not audio_bytes:
        raise StoreRetryable('held piece audio unavailable')
    store_intake_audio(
        uid,
        timestamp,
        audio_bytes,
        data_protection_level,
        survivors,
        transcript_segment_count,
        private_cloud_sync_enabled,
        conversation_id,
        retry_on=partial(_retry, checkpoint),
        **timing,
    )
